#include <chrono>
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#import <AppKit/AppKit.h>

#include "FlashNetwork.h"
#include <curl/curl.h>

extern "C" const char *ff_upload_trace() __attribute__((weak_import));

#include <string>
#include <vector>
#include <deque>
#include <mutex>
#include <atomic>
#include <algorithm>
#include <cmath>
#include <cstring>

static std::mutex stateMutex;

static std::string snapshot;
static std::string lastError;
static std::string clientId;
static std::string accessToken;
static std::string deviceId;
static std::string deviceTopic;
static std::string deviceSerial;
static std::string currentJobId;

static std::vector<std::string> topics;

static std::atomic<bool> online{false};
static std::atomic<bool> authenticated{false};
static std::atomic<bool> cancelled{false};
static std::atomic<double> lastUpdate{0};

static bool subscribed = false;

static double lastRequest = 0;

static void *connection = nullptr;

static double now()
{
    return [[NSDate date] timeIntervalSince1970];
}

static NSString *str(const char *v)
{
    if (!v) return @"";

    return [NSString stringWithUTF8String:v] ?: @"";
}

static id number(double value)
{
    return std::isfinite(value)
        ? @(value)
        : (id)[NSNull null];
}


// Bounded, credential-free diagnostic journal.

struct DiagEntry {
    unsigned long long id;
    double timestamp;
    std::string category;
    std::string message;
};

static std::mutex diagMutex;
static std::deque<DiagEntry> diagEntries;
static unsigned long long diagSequence = 0;

static void diag(
    const char *category,
    const std::string &message)
{
    std::lock_guard<std::mutex> lock(diagMutex);

    diagEntries.push_back({
        ++diagSequence,
        now(),
        category,
        message
    });

    while (diagEntries.size() > 400)
        diagEntries.pop_front();
}

extern "C" const char *ff_diag_snapshot()
{
    static thread_local std::string result;

    @autoreleasepool {

        std::lock_guard<std::mutex>
            lock(diagMutex);

        NSMutableArray *items =
            [NSMutableArray array];

        for (const auto &entry : diagEntries) {

            [items addObject:@{
                @"id": @(entry.id),
                @"timestamp": @(entry.timestamp),
                @"category": str(entry.category.c_str()),
                @"message": str(entry.message.c_str())
            }];
        }

        NSData *bytes =
            [NSJSONSerialization
                dataWithJSONObject:items
                options:0 error:nullptr];

        if (!bytes) return "[]";

        result.assign(
            (const char *)bytes.bytes,
            bytes.length);

        return result.c_str();
    }
}

static void error(const std::string &message)
{
    std::lock_guard<std::mutex> lock(stateMutex);
    lastError = message;
    diag("ERROR", message);
}

// =======================================
// MACOS KEYCHAIN
// =======================================

static NSDictionary *keychainQuery()
{
    return @{
        (__bridge id)kSecClass:
            (__bridge id)kSecClassGenericPassword,

        (__bridge id)kSecAttrService:
            @"BelarusYTV.FlashforgeCloud.Direct",

        (__bridge id)kSecAttrAccount:
            @"FlashforgeCloud"
    };
}

static int storeKeychainItem(NSDictionary *query, const char *value)
{
    @autoreleasepool {

        if (!value || !*value ||
            strpbrk(value, "\r\n"))
            return -1;

        NSData *data = [NSData
            dataWithBytes:value
            length:strlen(value)];

        OSStatus rc = SecItemUpdate(
            (__bridge CFDictionaryRef)query,
            (__bridge CFDictionaryRef)@{
                (__bridge id)kSecValueData: data
            });

        if (rc == errSecItemNotFound) {

            NSMutableDictionary *item =
                [query mutableCopy];

            item[(__bridge id)kSecValueData] = data;

            rc = SecItemAdd(
                (__bridge CFDictionaryRef)item,
                nullptr);
        }

        return (int)rc;
    }
}

static int readKeychainItem(NSDictionary *query, std::string &token)
{
    @autoreleasepool {

        NSMutableDictionary *q =
            [query mutableCopy];

        q[(__bridge id)kSecReturnData] = @YES;

        q[(__bridge id)kSecMatchLimit] =
            (__bridge id)kSecMatchLimitOne;

        CFTypeRef value = nullptr;

        OSStatus rc = SecItemCopyMatching(
            (__bridge CFDictionaryRef)q,
            &value);

        if (rc != errSecSuccess)
            return (int)rc;

        NSData *data = CFBridgingRelease(value);

        if (!data || !data.length)
            return -1;

        token.assign(
            (const char *)data.bytes,
            data.length);

        return 0;
    }
}

static int forgetKeychainItem(NSDictionary *query)
{
    @autoreleasepool {

        OSStatus rc = SecItemDelete(
            (__bridge CFDictionaryRef)
                query);

        return rc == errSecItemNotFound
            ? 0 : (int)rc;
    }
}

extern "C" int ff_store_token(const char *value)
{
    @autoreleasepool {
        return storeKeychainItem(keychainQuery(), value);
    }
}

static int readToken(std::string &token)
{
    @autoreleasepool {
        return readKeychainItem(keychainQuery(), token);
    }
}

extern "C" int ff_forget_token()
{
    @autoreleasepool {
        return forgetKeychainItem(keychainQuery());
    }
}

static NSDictionary *rememberedLoginQuery()
{
    NSMutableDictionary *query = [keychainQuery() mutableCopy];
    query[(__bridge id)kSecAttrService] = @"BelarusYTV.FlashforgeCloud.RememberedLogin";
    query[(__bridge id)kSecAttrSynchronizable] = @NO;
    return query;
}

extern "C" int ff_store_remembered_login(const char *data)
{
    @autoreleasepool {
        if (!data || strlen(data) >= 8192)
            return errSecParam;
        return storeKeychainItem(rememberedLoginQuery(), data);
    }
}

extern "C" int ff_read_remembered_login(char *buffer, size_t capacity)
{
    @autoreleasepool {
        std::string data;
        int rc = readKeychainItem(rememberedLoginQuery(), data);
        if (rc == 0) {
            if (!buffer || capacity <= data.size())
                rc = errSecParam;
            else
                memcpy(buffer, data.c_str(), data.size() + 1);
            std::fill(data.begin(), data.end(), '\0');
        }
        return rc;
    }
}

extern "C" int ff_has_remembered_login()
{
    @autoreleasepool {
        return SecItemCopyMatching((__bridge CFDictionaryRef)rememberedLoginQuery(), nullptr);
    }
}

extern "C" int ff_forget_remembered_login()
{
    @autoreleasepool {
        return forgetKeychainItem(rememberedLoginQuery());
    }
}

struct LoginResponse {
    char *data;
    size_t capacity;
    size_t used = 0;
};

static size_t appendLoginResponse(char *data, size_t size, size_t count, void *context)
{
    auto& reply = *static_cast<LoginResponse*>(context);
    if (size != 0 && count > (reply.capacity - reply.used - 1) / size)
        return 0;
    const size_t bytes = size * count;
    memcpy(reply.data + reply.used, data, bytes);
    reply.used += bytes;
    reply.data[reply.used] = '\0';
    return bytes;
}

extern "C" int ff_login_https(const char *query, char *response, size_t capacity, long *status)
{
    if (!query || !*query || !response || capacity == 0 || !status)
        return CURLE_BAD_FUNCTION_ARGUMENT;
    response[0] = '\0';
    *status = 0;
    CURL *curl = curl_easy_init();
    if (!curl)
        return CURLE_FAILED_INIT;
    std::string url = "https://auth.voxelshare.com/oauth/token?";
    url += query;
    LoginResponse reply{response, capacity};
    auto *headers = curl_slist_append(nullptr, "Accept: application/json");
    auto *next = headers ? curl_slist_append(headers, "Accept-Language: en-US") : nullptr;
    if (!next) {
        curl_slist_free_all(headers);
        curl_easy_cleanup(curl);
        std::fill(url.begin(), url.end(), '\0');
        return CURLE_OUT_OF_MEMORY;
    }
    headers = next;
    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, "");
    curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE, 0L);
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_USERAGENT, "FlashNetwork/3.5.0");
    curl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 1L);
    curl_easy_setopt(curl, CURLOPT_SSL_VERIFYHOST, 2L);
    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 0L);
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT_MS, 8000L);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 15000L);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, appendLoginResponse);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &reply);
    const int rc = curl_easy_perform(curl);
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, status);
    curl_easy_cleanup(curl);
    curl_slist_free_all(headers);
    std::fill(url.begin(), url.end(), '\0');
    return rc;
}

// =======================================
// TELEMETRY
// =======================================


static std::mutex ffLanMutex;
static std::string ffLanIp;

extern "C" const char *ff_lan_ip()
{
    static thread_local std::string result;

    std::lock_guard<std::mutex> lock(ffLanMutex);

    result = ffLanIp;

    return result.c_str();
}

static void ffRememberLanIp(
    const fnet_dev_detail_t *detail)
{
    if (!detail || !detail->ipAddr ||
        !*detail->ipAddr)
        return;

    std::lock_guard<std::mutex> lock(ffLanMutex);

    if (ffLanIp != detail->ipAddr) {

        ffLanIp = detail->ipAddr;

        fprintf(stderr,
            "[LAN CAMERA] Device IP received\n");

        fflush(stderr);
    }
}

static void saveDetail(
    const fnet_dev_detail_t *d,
    const char *source)
{
    ffRememberLanIp(d);

    if (!d || d->pid != 0x0029 ||
        d->nozzleCnt != 4)
        return;

    if (d->devId && *d->devId &&
        deviceId != d->devId)
        return;

    @autoreleasepool {

        NSMutableDictionary *tools =
            [NSMutableDictionary dictionary];

        for (int i = 0; i < 4; ++i) {

            NSMutableDictionary *t =
                [NSMutableDictionary dictionary];

            if (d->nozzleTemps)
                t[@"actual"] =
                    number(d->nozzleTemps[i]);

            if (d->nozzleTargetTemps)
                t[@"target"] =
                    number(d->nozzleTargetTemps[i]);

            const auto &station =
                d->matlStationInfo;

            if (station.slotInfos &&
                station.slotCnt >= 0 &&
                station.slotCnt <= 4) {

                for (int j = 0;
                     j < station.slotCnt; ++j) {

                    const auto &slot =
                        station.slotInfos[j];

                    if (slot.slotId != i+1)
                        continue;

                    t[@"material"] =
                        str(slot.materialName);

                    t[@"color"] =
                        str(slot.materialColor);

                    t[@"present"] =
                        @(slot.hasFilament == 1);
                }
            }

            tools[
                [NSString stringWithFormat:
                    @"T%d", i+1]
            ] = t;
        }

        double stamp = now();

        NSDictionary *data = @{
            @"status": str(d->status),
            @"material_action":
                @(d->matlStationInfo.stateAction),
            @"has_job": @(d->jobId && *d->jobId),
            @"firmware": str(d->firmwareVersion),
            @"progress":
                number(d->printProgress * 100.0),

            @"layer": @(d->printLayer),
            @"layers": @(d->targetPrintLayer),

            @"filename": str(d->printFileName),
            @"duration": number(d->printDuration),
            @"estimated": number(d->estimatedTime),

            @"tools": tools,

            @"bed": @{
                @"actual": number(d->platTemp),
                @"target": number(d->platTargetTemp)
            },

            @"chamber": @{
                @"actual": number(d->chamberTemp),
                @"target": number(d->chamberTargetTemp)
            },

            @"speed": number(d->printSpeedAdjust),

            @"active_slot":
                @(d->matlStationInfo.currentSlot),

            @"cooling": number(d->coolingFanSpeed),
            @"chamber_fan":
                number(d->chamberFanSpeed),

            @"light": str(d->lightStatus),

            @"camera_url":
                str(d->cameraStreamUrl),
            @"camera": @(
                d->cameraStreamUrl &&
                *d->cameraStreamUrl),

            @"source": str(source),
            @"updated": @(stamp)
        };

        NSData *encoded =
            [NSJSONSerialization
                dataWithJSONObject:data
                options:0 error:nullptr];

        if (!encoded) return;

        std::lock_guard<std::mutex> lock(stateMutex);

        snapshot.assign(
            (const char *)encoded.bytes,
            encoded.length);

        currentJobId = d->jobId ? d->jobId : "";
        lastUpdate = stamp;
        if (lastError == "HTTPS refresh failed" ||
            (std::strcmp(source, "MQTT") == 0 &&
             (lastError == "MQTT unavailable; HTTPS active" ||
              lastError == "MQTT connection unavailable")))
            lastError.clear();

        static double lastReport = 0;
        static std::string previousSource;
        static bool previousCamera = false;

        bool hasCamera =
            d->cameraStreamUrl &&
            *d->cameraStreamUrl;

        if (stamp-lastReport >= 15 ||
            previousSource != source ||
            previousCamera != hasCamera) {

            diag(
                "TELEMETRY",
                std::string(source) +
                " detail received; camera=" +
                (hasCamera ? "available" : "empty")
            );

            lastReport = stamp;
            previousSource = source;
            previousCamera = hasCamera;
        }
    }
}

static void statusCallback(
    fnet_conn_status_t status, void *)
{
    online =
        status == FNET_CONN_STATUS_CONNECTED;

    diag("MQTT",
        online ? "Connected" : "Disconnected");
}

static void readCallback(
    fnet_conn_read_data_t *r, void *)
{
    if (!r) return;

    switch (r->type) {

        case FNET_CONN_READ_DEVICE_DETAIL:

            saveDetail(
                (fnet_dev_detail_t *)r->data,
                "MQTT");

            fnet_freeDevDetail(
                (fnet_dev_detail_t *)r->data);

            break;

        case FNET_CONN_READ_DEVICE_KEEP_ALIVE:
        case FNET_CONN_READ_SYS_NOTIFY:
        case FNET_CONN_READ_UPDATE_NOTIFY:

            fnet_freeString(
                (const char *)r->data);

            break;

        case FNET_CONN_READ_JOB_DOWNLOAD:
        case FNET_CONN_READ_JOB_UNZIP:

            fnet_freeJobInfo(
                (fnet_job_info_t *)r->data);

            break;

        case FNET_CONN_READ_SYNC_LOGIN:

            fnet_freeSyncLoginInfo(
                (fnet_sync_login_info_t *)r->data);

            break;

        case FNET_CONN_READ_SYNC_BIND_DEVICE:
        case FNET_CONN_READ_SYNC_UNBIND_DEVICE:

            fnet_freeSyncBindInfo(
                (fnet_sync_bind_info_t *)r->data);

            break;

        case FNET_CONN_READ_SYNC_ONLINE:
        case FNET_CONN_READ_SYNC_OFFLINE:

            fnet_freeSyncOnlineInfo(
                (fnet_sync_online_info_t *)r->data);

            break;

        case FNET_CONN_READ_SLICE_STATE:

            fnet_freeSliceState(
                (fnet_slice_state_t *)r->data);

            break;

        case FNET_CONN_READ_UPLOAD_LOG:

            fnet_freeUploadLogInfo(
                (fnet_upload_log_info_t *)r->data);

            break;

        default:
            break;
    }

    fnet_freeString(r->topic);
}

static int refreshDetail()
{
    lastRequest = now();

    fnet_dev_product_t *product = nullptr;
    fnet_dev_detail_t *detail = nullptr;

    diag("HTTPS", "Device detail requested");
    int rc = fnet_getWanDevProductDetail(
        clientId.c_str(),
        accessToken.c_str(),
        deviceId.c_str(),
        &product,
        &detail,
        8000);
    diag("HTTPS", "Device detail result=" + std::to_string(rc));

    if (rc == 0 && detail)
        saveDetail(detail, "HTTPS");

    if (product)
        fnet_freeDevProduct(product);

    if (detail)
        fnet_freeDevDetail(detail);

    return rc;
}

// =======================================
// DIRECT CLOUD SESSION
// =======================================

extern "C" void ff_request_stop()
{
    cancelled = true;
}

extern "C" void ff_close()
{
    if (connection || authenticated)
        diag("AUTH", "Closing cloud session");
    if (connection) {

        fnet_freeConnection(connection);

        connection = nullptr;
    }

    online = false;
    authenticated = false;
    subscribed = false;

    std::fill(
        accessToken.begin(),
        accessToken.end(), '\0');

    accessToken.clear();
    deviceId.clear();

    {
        std::lock_guard<std::mutex> lock(ffLanMutex);
        ffLanIp.clear();
    }

    deviceSerial.clear();
    deviceTopic.clear();
    topics.clear();
}

static int fail(const char *stage, int rc)
{
    error(
        std::string(stage) +
        ": " + std::to_string(rc));

    ff_close();

    return rc ? rc : -1;
}

extern "C" int ff_open()
{
    diag("AUTH", "Opening cloud session");
    @autoreleasepool {

        ff_close();

        cancelled = false;

        {
            std::lock_guard<std::mutex>
                lock(stateMutex);

            snapshot.clear();
            lastError.clear();
        }

        lastUpdate = 0;

        diag("AUTH", "Reading macOS Keychain");

        int rc = readToken(accessToken);

        diag("AUTH",
            "Keychain result=" + std::to_string(rc));

        if (rc)
            return fail("Keychain", rc);

        clientId = "pc_" + std::string(
            [[[NSUUID UUID] UUIDString]
                UTF8String]);

        rc = fnet_initlize(nullptr, nullptr);

        if (rc)
            return fail("Initialization", rc);

        if (cancelled)
            return fail("Stopped", -1);

        fnet_user_profile_t *profile = nullptr;

        diag("HTTPS", "User profile requested");
        rc = fnet_getUserProfile(
            accessToken.c_str(),
            &profile, 8000);
        diag("HTTPS", "User profile result=" + std::to_string(rc));

        if (rc || !profile) {

            if (profile)
                fnet_freeUserProfile(profile);

            return fail("Authorization", rc);
        }

        std::string email =
            profile->email ? profile->email : "";

        fnet_freeUserProfile(profile);

        if (cancelled)
            return fail("Stopped", -1);

        fnet_bind_account_relp_result_t *rel =
            nullptr;

        diag("HTTPS", "Account relation requested");
        rc = fnet_bindAccountRelp(
            clientId.c_str(),
            accessToken.c_str(),
            email.c_str(),
            &rel,
            8000);
        diag("HTTPS", "Account relation result=" + std::to_string(rc));

        if (rel)
            fnet_freeBindAccountRelpResult(rel);

        if (rc)
            return fail("Account relation", rc);

        if (cancelled)
            return fail("Stopped", -1);

        fnet_wan_dev_info_t *devices = nullptr;
        int count = 0;

        diag("HTTPS", "Device list requested");
        rc = fnet_getWanDevList(
            clientId.c_str(),
            accessToken.c_str(),
            31, 15,
            &devices, &count, 8000);
        diag("HTTPS", "Device list result=" + std::to_string(rc));

        if (!rc && count == 1 && devices &&
            devices[0].devId) {

            deviceId = devices[0].devId;
            deviceSerial = devices[0].serialNumber ? devices[0].serialNumber : "";

            if (devices[0].devTopic &&
                *devices[0].devTopic)

                {
                deviceTopic = devices[0].devTopic;
                topics.emplace_back(deviceTopic);
            }
        }

        if (devices)
            fnet_freeWanDevList(devices, count);

        if (rc)
            return fail("Device list", rc);
        if (deviceId.empty()) {
            if (count == 0)
                return fail("Device list empty", -1);
            if (count > 1)
                return fail("Device list multiple", -1);
            return fail("Device list", -1);
        }

        if (cancelled)
            return fail("Stopped", -1);

        rc = refreshDetail();

        if (rc == FNET_UNAUTHORIZED)
            return fail("Device detail", rc);

        // A printer that is still starting may have no HTTPS detail yet.
        // Keep the account session open so MQTT and the HTTPS fallback can recover.
        if (rc || lastUpdate.load() == 0)
            diag("HTTPS", "Initial device detail unavailable; waiting for telemetry");

        authenticated = true;

        diag("AUTH", "Cloud authorization successful");

        if (cancelled)
            return fail("Stopped", -1);

        fnet_mqtt_config_t *mqtt = nullptr;

        diag("HTTPS", "MQTT configuration requested");
        rc = fnet_getMqttConfig(
            clientId.c_str(),
            accessToken.c_str(),
            &mqtt, 8000);
        diag("HTTPS", "MQTT configuration result=" + std::to_string(rc));

        if (rc || !mqtt) {

            if (mqtt)
                fnet_freeMqttConfig(mqtt);

            error("MQTT unavailable; HTTPS active");

            return 0;
        }

        if (mqtt->userTopic &&
            *mqtt->userTopic)

            topics.emplace_back(mqtt->userTopic);

        if (mqtt->commonTopics &&
            mqtt->commonTopicCnt >= 0 &&
            mqtt->commonTopicCnt <= 98) {

            for (int i = 0;
                 i < mqtt->commonTopicCnt; ++i) {

                if (mqtt->commonTopics[i] &&
                    *mqtt->commonTopics[i])

                    topics.emplace_back(
                        mqtt->commonTopics[i]);
            }
        }

        fnet_freeMqttConfig(mqtt);

        std::sort(topics.begin(), topics.end());

        topics.erase(
            std::unique(topics.begin(), topics.end()),
            topics.end());

        if (cancelled)
            return fail("Stopped", -1);

        fnet_conn_settings_t settings{};

        settings.clientId = clientId.c_str();
        settings.statusCallback = statusCallback;
        settings.readCallback = readCallback;

        diag("MQTT", "Creating connection");

        rc = fnet_createConnection(
            &connection, &settings);

        if (rc)
            error("MQTT connection unavailable");

        return 0;
    }
}

static int ff58OriginalTick()
{
    if (cancelled || !authenticated)
        return -1;

    if (connection && online &&
        !subscribed && !topics.empty()) {

        std::vector<const char *> ptrs;

        for (const auto &topic : topics)
            ptrs.push_back(topic.c_str());

        fnet_conn_subscribe_data_t sub{};

        sub.topics = ptrs.data();
        sub.topicCnt = (int)ptrs.size();

        subscribed =
            fnet_connectionSubscribe(
                connection, &sub) == 0;

        diag("MQTT",
            subscribed
                ? "Subscriptions established"
                : "Subscription failed");
    }

    // MQTT may send full status less frequently
    // while the printer is idle.
    // Use a rate-limited HTTPS fallback.

    if (now() - lastUpdate.load() > 30 &&
        now() - lastRequest > 30) {

        int rc = refreshDetail();

        if (rc == FNET_UNAUTHORIZED) {

            error("Authorization expired");

            return rc;
        }

        if (rc)
            error("HTTPS refresh failed");
    }

    return 0;
}

extern "C" const char *ff_snapshot()
{
    static thread_local std::string result;

    @autoreleasepool {

        std::lock_guard<std::mutex>
            lock(stateMutex);

        NSMutableDictionary *d =
            [NSMutableDictionary dictionary];

        if (!snapshot.empty()) {

            NSData *data = [NSData
                dataWithBytes:snapshot.data()
                length:snapshot.size()];

            id parsed = [NSJSONSerialization
                JSONObjectWithData:data
                options:0 error:nullptr];

            if ([parsed isKindOfClass:
                    [NSDictionary class]])

                [d addEntriesFromDictionary:parsed];
        }

        d[@"authenticated"] =
            @(authenticated.load());

        d[@"mqtt"] = @(online.load());

        d[@"error"] = str(lastError.c_str());

        NSData *encoded =
            [NSJSONSerialization
                dataWithJSONObject:d
                options:0 error:nullptr];

        if (!encoded)
            return "{}";

        result.assign(
            (const char *)encoded.bytes,
            encoded.length);

        return result.c_str();
    }
}


// All operations below are called only from
// the existing cloud worker thread.

static const char *actionResult(NSDictionary *d)
{
    diag("CMD", "Action result=" +
        std::to_string([d[@"rc"] intValue]));
    static thread_local std::string result;

    NSData *encoded =
        [NSJSONSerialization
            dataWithJSONObject:d
            options:0 error:nullptr];

    if (!encoded)
        return "{\"rc\":-1}";

    result.assign(
        (const char *)encoded.bytes,
        encoded.length);

    return result.c_str();
}

static const char *actionCode(
    int rc, NSString *message)
{
    return actionResult(@{
        @"rc": @(rc),
        @"message": message
    });
}

static int sendControl(
    fnet_conn_write_data_type_t type,
    const void *data)
{
    if (!authenticated || !online ||
        cancelled || !connection ||
        deviceTopic.empty())
        return -1;

    fnet_conn_write_data_t w{};

    w.type = type;
    w.data = data;
    w.topic = deviceTopic.c_str();
    w.qos = 1;

    diag("CMD",
        "MQTT publish type=" +
        std::to_string((int)type));

    int rc = fnet_connectionSend(connection, &w);

    diag("CMD",
        "MQTT publish result=" +
        std::to_string(rc));

    return rc;
}




static std::mutex ff511Mutex;
static std::atomic<bool> ff511Active{false};
static std::atomic<bool> ff511Cancelled{false};

static long long ff511Sent = 0;
static long long ff511Total = 0;
static int ff511Stage = 0;

extern "C" int ff511_begin()
{
    bool expected = false;

    if (!ff511Active.compare_exchange_strong(
            expected, true))
        return -1;

    std::lock_guard<std::mutex> lock(ff511Mutex);

    ff511Cancelled = false;
    ff511Sent = 0;
    ff511Total = 0;
    ff511Stage = 0;
    return 0;
}

extern "C" void ff511_cancel()
{
    ff511Cancelled = true;
}

extern "C" void ff511_end()
{
    ff511Active = false;
}

extern "C" int ff511_progress(
    long long *sent, long long *total)
{
    std::lock_guard<std::mutex> lock(ff511Mutex);

    if (sent) *sent = ff511Sent;
    if (total) *total = ff511Total;

    return ff511Stage;
}

static int ff511Callback(
    long long sent, long long total, void *)
{
    if (ff511Cancelled || cancelled)
        return 1;

    if (total > 0) {

        std::lock_guard<std::mutex> lock(ff511Mutex);

        ff511Stage = 1;
        ff511Total = total;

        ff511Sent = std::max(
            ff511Sent,
            std::min(sent, total));
    }

    return 0;
}

static void ff511Result(bool success)
{
    std::lock_guard<std::mutex> lock(ff511Mutex);

    ff511Stage = success ? 2 : -1;

    if (success)
        ff511Sent = ff511Total;
}

extern "C" int ff511_selftest()
{
    if (ff511_begin() != 0)
        return 1;

    long long sent = 0;
    long long total = 0;

    ff511Callback(250, 1000, nullptr);

    bool ok =
        ff511_progress(&sent, &total) == 1 &&
        sent == 250 && total == 1000;

    ff511Callback(750, 1000, nullptr);

    ok = ok &&
        ff511_progress(&sent, &total) == 1 &&
        sent == 750;

    ff511Result(true);

    ok = ok &&
        ff511_progress(&sent, &total) == 2 &&
        sent == 1000;

    ff511_cancel();

    ok = ok &&
        ff511Callback(900, 1000, nullptr) != 0;

    ff511_end();

    fprintf(stderr,
        "[PROGRESS TEST] %s\n",
        ok ? "PASSED" : "FAILED");

    return ok ? 0 : 1;
}




static bool ff512Identity(id requested)
{
    if (!authenticated || !online ||
        !subscribed || cancelled ||
        deviceId.empty() ||
        deviceSerial.empty() ||
        deviceTopic.empty())
        return false;

    if (![requested isKindOfClass:
            [NSString class]])
        return false;

    if ([requested isEqualToString:
            str(deviceId.c_str())]) {

        diag("PRINT", "IDENTITY: cloud ID");
        return true;
    }

    if ([requested isEqualToString:
            str(deviceSerial.c_str())]) {

        diag("PRINT", "IDENTITY: physical serial");
        return true;
    }

    NSArray *aliases = @[@"127.0.0.1:18765", @"VIRTUAL-C5P-001"];

    if ([aliases containsObject:requested]) {

        // The cloud session accepts exactly one
        // device. Resolve the known virtual bridge
        // to that authenticated device.

        diag("PRINT",
            "IDENTITY: verified virtual bridge");

        return true;
    }

    diag("ERROR", "IDENTITY: unknown device alias");

    return false;
}

static void ff512SetStage(int stage)
{
    std::lock_guard<std::mutex> lock(ff511Mutex);
    ff511Stage = stage;
}



static bool ff515RepeatReady(NSDictionary *q)
{
    if (![q[@"repeat_history"] boolValue]) return true;
    const double requestedAt = now();
    if (refreshDetail() != 0 || !online || !subscribed || cancelled || ff511Cancelled)
        return false;
    NSDictionary *d = nil;
    {
        std::lock_guard<std::mutex> lock(stateMutex);
        NSData *bytes = [NSData dataWithBytes:snapshot.data() length:snapshot.size()];
        id parsed = [NSJSONSerialization JSONObjectWithData:bytes options:0 error:nullptr];
        if ([parsed isKindOfClass:[NSDictionary class]]) d = parsed;
    }
    if (![d[@"updated"] isKindOfClass:[NSNumber class]] ||
        [d[@"updated"] doubleValue] < requestedAt ||
        ![d[@"status"] isEqualToString:@"ready"] ||
        ![d[@"material_action"] isKindOfClass:[NSNumber class]] ||
        [d[@"material_action"] intValue] != 0) return false;
    NSDictionary *tools = d[@"tools"];
    if (![tools isKindOfClass:[NSDictionary class]]) return false;
    for (NSDictionary *r in q[@"mapping"]) {
        int slot = [r[@"slot"] intValue];
        if (slot < 1 || slot > 4) return false;
        NSDictionary *t = tools[[NSString stringWithFormat:@"T%d", slot]];
        if (![t isKindOfClass:[NSDictionary class]] || ![t[@"present"] boolValue]) return false;
        NSString *mat = t[@"material"];
        NSString *color = t[@"color"];
        NSString *expectedMat = r[@"material"];
        NSString *expectedColor = r[@"target"];
        if (![mat isKindOfClass:[NSString class]] || ![color isKindOfClass:[NSString class]] ||
            ![expectedMat isKindOfClass:[NSString class]] || ![expectedColor isKindOfClass:[NSString class]]) return false;
        NSString *(^canonicalColor)(NSString *) = ^NSString *(NSString *v) {
            NSString *s = ([v hasPrefix:@"#"] ? [v substringFromIndex:1] : v).uppercaseString;
            if (s.length != 6 && s.length != 8) return nil;
            if ([s rangeOfString:@"^[0-9A-F]+$" options:NSRegularExpressionSearch].location == NSNotFound)
                return nil;
            return [s substringToIndex:6];
        };
        NSString *actualRgb = canonicalColor(color);
        NSString *expectedRgb = canonicalColor(expectedColor);
        if ([mat caseInsensitiveCompare:expectedMat] != NSOrderedSame ||
            !actualRgb || !expectedRgb || ![actualRgb isEqualToString:expectedRgb]) return false;
    }
    return true;
}

static int submitCloudJob(
    NSDictionary *q,
    NSString *name,
    fnet_clound_gcode_data_t *storage)
{
    if (!storage || !online || !subscribed ||
        cancelled || deviceSerial.empty())
        return -1;

    if (![q[@"device"] isEqualToString:
            str(deviceId.c_str())])
        return -1;

    NSArray *rows = q[@"mapping"];

    if (![rows isKindOfClass:[NSArray class]] ||
        rows.count < 1 || rows.count > 4)
        return -1;

    std::vector<fnet_material_mapping_t> maps;

    bool usedTools[4] = {};

    for (NSDictionary *r in rows) {

        if (![r isKindOfClass:[NSDictionary class]])
            return -1;

        int tool = [r[@"tool"] intValue];
        int slot = [r[@"slot"] intValue];

        if (tool < 0 || tool > 3 ||
            slot != tool + 1 ||
            usedTools[tool])
            return -1;

        usedTools[tool] = true;

        if (![r[@"material"] isKindOfClass:
                [NSString class]] ||
            ![r[@"source"] isKindOfClass:
                [NSString class]] ||
            ![r[@"target"] isKindOfClass:
                [NSString class]])
            return -1;

        fnet_material_mapping_t m{};

        m.toolId = tool;
        m.slotId = slot;
        m.materialName =
            [r[@"material"] UTF8String];
        m.toolMaterialColor =
            [r[@"source"] UTF8String];
        m.slotMaterialColor =
            [r[@"target"] UTF8String];

        maps.push_back(m);

        fprintf(stderr,
            "[FF JOB] tool=%d slot=%d material=%s\n",
            tool, slot, m.materialName);
    }

    const char *devices[] = {
        deviceId.c_str()
    };

    const char *serials[] = {
        deviceSerial.c_str()
    };

    NSString *thumbName =
        [[name stringByDeletingPathExtension]
            stringByAppendingPathExtension:@"png"];

    std::string thumbFilename =
        thumbName.UTF8String;

    fnet_clound_job_data_t j{};

    j.devIds = devices;
    j.devSerialNumbers = serials;
    j.devCnt = 1;

    j.gcodeName = name.UTF8String;
    j.gcodeType = "3mf";
    j.gcodeMd5 = [q[@"gcode_md5"] UTF8String];
    j.gcodeSize = [q[@"gcode_size"] longLongValue];

    j.thumbName = thumbFilename.c_str();
    j.thumbType = "png";
    j.thumbMd5 = [q[@"thumb_md5"] UTF8String];
    j.thumbSize = [q[@"thumb_size"] longLongValue];

    j.bucketName = storage->bucketName;
    j.endpoint = storage->endpoint;
    j.gcodeStorageKey = storage->gcodeStorageKey;
    j.gcodeStorageUrl = storage->gcodeStorageUrl;
    j.thumbStorageKey = storage->thumbStorageKey;
    j.thumbStorageUrl = storage->thumbStorageUrl;

    j.unionId = "";
    j.plateNo = [q[@"plate"] intValue];

    j.printNow = 1;

    j.levelingBeforePrint =
        [q[@"leveling"] boolValue];

    j.flowCalibration =
        [q[@"flow"] boolValue];

    j.firstLayerInspection =
        [q[@"inspection"] boolValue];

    j.timeLapseVideo =
        [q[@"timelapse"] boolValue];

    j.useMatlStation =
        [q[@"use_ms"] boolValue];

    j.gcodeToolCnt = (int)maps.size();
    j.materialMappings = maps.data();

    fprintf(stderr,
        "[FF JOB] leveling=%d flow=%d "
        "inspection=%d timelapse=%d tools=%d\n",
        j.levelingBeforePrint,
        j.flowCalibration,
        j.firstLayerInspection,
        j.timeLapseVideo,
        j.gcodeToolCnt);

    fflush(stderr);

    // Refresh immediately before creating a job.
    // Preserve native lifecycle protection.

    
    if (refreshDetail() != 0 ||
        cancelled || !online ||
        ff511Cancelled) {

        diag("ERROR", "JOB: pre-create check failed");
        return -2314;
    }

    if (!ff515RepeatReady(q)) {
        diag("ERROR", "Archive repeat blocked: printer busy or materials changed");
        return -2316;
    }

    diag("PRINT", "CREATE JOB STARTED");


    fnet_add_clound_job_result_t *jobs = nullptr;
    int count = 0;

    int rc = fnet_wanDevAddCloundJob(
        clientId.c_str(),
        accessToken.c_str(),
        &j, &jobs, &count, 30000);

    
    diag("PRINT",
        "CREATE JOB RESULT=" + std::to_string(rc) +
        "; count=" + std::to_string(count));

    if (jobs && count == 1) {

        diag("PRINT",
            "CREATE JOB device error=" +
            std::to_string((int)jobs[0].error));
    }

    std::string jobId;

    if (rc == 0 && jobs && count == 1 &&
        jobs[0].error == FNET_ADD_CLOUND_JOB_OK &&
        jobs[0].jobId && jobs[0].devId &&
        deviceId == jobs[0].devId)
        jobId = jobs[0].jobId;

    if (jobs)
        fnet_freeAddCloudJobResults(jobs, count);

    if (jobId.empty()) {
        fprintf(stderr,
            "[FF JOB] Creation not confirmed. "
            "Do not retry automatically.\n");
        fflush(stderr);
        return -1;
    }

    fprintf(stderr, "[FF JOB] CREATED\n");

    
    diag("PRINT", "CREATE JOB CONFIRMED");

    if (cancelled || !online ||
        ff511Cancelled) {

        diag("ERROR",
            "Job exists; MQTT start not sent. "
            "Check printer before retry");

        return -2315;
    }

    const char *ids[] = {jobId.c_str()};
    j.jobIds = ids;

    
    diag("PRINT", "MQTT START REQUEST");

    rc = sendControl(
        FNET_CONN_WRITE_START_CLOUND_JOB,
        &j);

    diag("PRINT",
        "MQTT START RESULT=" + std::to_string(rc));


    if (rc != 0) {
        fprintf(stderr,
            "[FF JOB] Start uncertain; do not retry\n");
        fflush(stderr);
        return rc;
    }

    
    ff512SetStage(3);

    diag("PRINT",
        "Waiting for device acknowledgment");

    fprintf(stderr,
        "[FF JOB] MQTT START SENT\n");

    fflush(stderr);

    // Confirm that the device reports the new job ID.

    double deadline = now() + 30.0;

    while (!cancelled && now() < deadline) {

        int detailRc = refreshDetail();

        std::string observed;

        {
            std::lock_guard<std::mutex> lock(stateMutex);
            observed = currentJobId;
        }

        if (detailRc == 0 && observed == jobId) {
            fprintf(stderr,
                "[FF JOB] DEVICE ACKNOWLEDGED JOB\n");
            fflush(stderr);
            return 0;
        }

        [NSThread sleepForTimeInterval:1.0];
    }

    fprintf(stderr,
        "[FF JOB] ACK TIMEOUT. Check printer. "
        "Do not resend.\n");

    fflush(stderr);

    return -1;
}

extern "C" const char *ff_action(
    const char *request)
{
    @autoreleasepool {

        if (!request || !authenticated ||
            cancelled)
            return actionCode(
                -1, @"Нет облачного подключения");

        NSData *bytes = [NSData
            dataWithBytes:request
            length:strlen(request)];

        id obj = [NSJSONSerialization
            JSONObjectWithData:bytes
            options:0 error:nullptr];

        if (![obj isKindOfClass:
                [NSDictionary class]])
            return actionCode(
                -1, @"Неверный запрос");

        NSDictionary *q = obj;

        NSString *cmd = q[@"cmd"];

        if (![cmd isKindOfClass:
                [NSString class]])
            return actionCode(
                -1, @"Неверная команда");

        
        NSArray *known = @[
            @"material", @"light", @"camera", @"temperature",
            @"job", @"refresh", @"files",
            @"timelapses", @"download_video", @"upload_probe"
        ];

        diag("CMD",
            std::string("Request: ") +
            ([known containsObject:cmd]
                ? cmd.UTF8String
                : "unknown"));

        
        // Upload-only integration test.
        // Never creates or starts a print job.

        if ([cmd isEqualToString:@"upload_probe"]) {

            if (!online || !subscribed)
                return actionCode(-1, @"MQTT not ready");

            NSString *file = q[@"file"];
            NSString *thumb = q[@"thumb"];
            NSString *name = q[@"name"];

            if (![file isKindOfClass:[NSString class]] ||
                ![thumb isKindOfClass:[NSString class]] ||
                ![name isKindOfClass:[NSString class]] ||
                !file.length || !thumb.length ||
                !name.length)
                return actionCode(-1, @"Invalid files");

            
            bool serialOK = !deviceSerial.empty();

            bool deviceOK = ff512Identity(q[@"device"]);

            NSArray *rows = q[@"mapping"];

            bool mappingOK =
                [rows isKindOfClass:[NSArray class]] &&
                rows.count >= 1 && rows.count <= 4;

            bool used[4] = {};

            if (mappingOK) {

                for (id row in rows) {

                    if (![row isKindOfClass:
                            [NSDictionary class]] ||
                        ![row[@"tool"] isKindOfClass:
                            [NSNumber class]] ||
                        ![row[@"slot"] isKindOfClass:
                            [NSNumber class]]) {
                        mappingOK = false;
                        break;
                    }

                    int tool = [row[@"tool"] intValue];
                    int slot = [row[@"slot"] intValue];

                    if (tool < 0 || tool > 3 ||
                        slot != tool + 1 ||
                        used[tool] ||
                        ![row[@"material"] isKindOfClass:
                            [NSString class]] ||
                        ![row[@"source"] isKindOfClass:
                            [NSString class]] ||
                        ![row[@"target"] isKindOfClass:
                            [NSString class]]) {

                        mappingOK = false;
                        break;
                    }

                    used[tool] = true;
                }
            }

            diag("PRINT",
                std::string("PREFLIGHT serial present=") +
                std::to_string(serialOK));

            diag("PRINT",
                std::string("PREFLIGHT device ID matches=") +
                std::to_string(deviceOK));

            diag("PRINT",
                std::string("PREFLIGHT requested ID length=") +
                std::to_string(
                    [q[@"device"] isKindOfClass:
                        [NSString class]]
                        ? [q[@"device"] length] : 0));

            diag("PRINT",
                std::string("PREFLIGHT cloud ID length=") +
                std::to_string(deviceId.size()));

            diag("PRINT",
                std::string("PREFLIGHT mapping valid=") +
                std::to_string(mappingOK));

            diag("PRINT",
                std::string("PREFLIGHT online=") +
                std::to_string(bool(online)));

            diag("PRINT",
                std::string("PREFLIGHT subscribed=") +
                std::to_string(bool(subscribed)));

            diag("PRINT",
                std::string("PREFLIGHT cancelled=") +
                std::to_string(bool(cancelled)));

            diag("PRINT",
                std::string("PREFLIGHT live=") +
                std::to_string(
                    bool([q[@"live"] boolValue])));

            
            if (!serialOK || !deviceOK ||
                !mappingOK ||
                !online || !subscribed ||
                cancelled || !ff511Active) {

                diag("ERROR",
                    "PREFLIGHT FAILED; no upload");

                ff512SetStage(-1);

                return actionCode(
                    -2310, @"Print validation failed");
            }

            if (!ff515RepeatReady(q)) {
                diag("ERROR", "Archive repeat blocked before upload: printer busy or materials changed");
                ff512SetStage(-1);
                return actionCode(-2316, @"Принтер занят или материалы изменились");
            }

            diag("PRINT", "PREFLIGHT PASSED");

            if (ff511Cancelled) {

                ff511Result(false);
                return actionCode(
                    -2301, @"Upload cancelled");
            }


fnet_send_gcode_data_t req{};

            req.gcodeFilePath = file.UTF8String;
            req.thumbFilePath = thumb.UTF8String;
            req.gcodeDstName = name.UTF8String;
            req.printNow = 0;
            req.callback = ff511Callback;
            req.callbackData = nullptr;

            fnet_clound_gcode_data_t *result = nullptr;

            diag("PRINT", "UPLOAD STARTED");

            // Upload-only is safe to retry once. Job creation and start stay outside this loop.
            int rc = FNET_ERROR;
            for (int attempt = 1; attempt <= 2; ++attempt) {
                if (ff511Cancelled || cancelled)
                    break;
                rc = fnet_wanDevSendGcodeClound(
                    clientId.c_str(), accessToken.c_str(),
                    &req, &result, 120000);

                const char *trace = ff_upload_trace ? ff_upload_trace() : nullptr;
                if (trace && *trace)
                    diag("PRINT", "UPLOAD attempt=" + std::to_string(attempt) + " " + trace);

                if (rc != FNET_TIMEOUT || attempt == 2 || result ||
                    ff511Cancelled || cancelled)
                    break;
                diag("PRINT", "UPLOAD timeout; retrying file transfer before job creation");
            }

            bool success =
                rc == FNET_OK && result &&
                !ff511Cancelled && !cancelled;

            ff511Result(success);

            diag("PRINT",
                "UPLOAD RESULT=" + std::to_string(rc));

            if (!success) {

                if (result)
                    fnet_freeCloundGcodeData(result);

                return actionCode(
                    (ff511Cancelled || cancelled) ? -2301 :
                        (rc ? rc : -2302),
                    rc == FNET_TIMEOUT && !ff511Cancelled && !cancelled
                        ? @"Истекло время загрузки файлов в Flashforge Cloud"
                        : @"Загрузка файлов не завершена");
            }

            if (![q[@"live"] boolValue]) {

                fnet_freeCloundGcodeData(result);

                diag("PRINT", "Upload-only complete");

                return actionCode(
                    -2300, @"Upload verified");
            }

            // Resolve the already validated alias
            // to the actual authenticated cloud ID.

            NSMutableDictionary *jobRequest =
                [q mutableCopy];

            jobRequest[@"device"] =
                str(deviceId.c_str());

            diag("PRINT",
                "UPLOAD VERIFIED; creating cloud job");

            if (ff511Cancelled) {

                fnet_freeCloundGcodeData(result);
                ff512SetStage(-1);

                return actionCode(
                    -2301, @"Cancelled before job creation");
            }

            rc = submitCloudJob(
                jobRequest, name, result);

            fnet_freeCloundGcodeData(result);

            ff512SetStage(rc == 0 ? 4 : -1);

            diag("PRINT",
                "JOB SUBMISSION RESULT=" +
                std::to_string(rc));

            if (rc == 0) {

                diag("PRINT", "DEVICE ACKNOWLEDGED");

                return actionCode(
                    0, @"Print accepted");
            }

            return actionCode(
                rc,
                @"Job not confirmed. Check printer");


        }


        // Read-only file list.

        if ([cmd isEqualToString:@"files"]) {

            fnet_gcode_data_t *files = nullptr;
            int count = 0;

            diag("HTTPS", "Printer file list requested");
            int rc = fnet_getWanDevGcodeList(
                clientId.c_str(),
                accessToken.c_str(),
                deviceId.c_str(),
                &files, &count, 15000);
            diag("HTTPS", "Printer file list result=" + std::to_string(rc));

            NSMutableArray *items =
                [NSMutableArray array];

            if (!rc && files &&
                count >= 0 && count <= 10000) {

                for (int i=0; i<count; ++i)
                    [items addObject:@{
                        @"name":
                            str(files[i].fileName),
                        @"weight":
                            number(files[i].totalFilamentWeight),
                        @"time":
                            number(files[i].printingTime),
                        @"tools":
                            @(files[i].gcodeToolCnt),
                        @"thumbnail":
                            str(files[i].thumbUrl)
                    }];
            }


            if (!rc && files && count >= 0 &&
                count <= 10000) {

                for (int i = 0; i < count; ++i) {

                    const auto &f = files[i];

                    if (!f.gcodeToolDatas ||
                        f.gcodeToolCnt < 1 ||
                        f.gcodeToolCnt > 64)
                        continue;

                    for (int k = 0;
                         k < f.gcodeToolCnt; ++k) {

                        const auto &t =
                            f.gcodeToolDatas[k];

                        fprintf(stderr,
                            "[FF TOOLMAP] file=%d "
                            "tools=%d toolId=%d "
                            "slotId=%d material=%s "
                            "color=%s\n",
                            i,
                            f.gcodeToolCnt,
                            t.toolId,
                            t.slotId,
                            t.materialName ?
                                t.materialName : "",
                            t.materialColor ?
                                t.materialColor : "");

                    }
                }

                fflush(stderr);
            }

            if (files)
                fnet_freeGcodeList(files,count);

            return actionResult(@{
                @"rc": @(rc),
                @"kind": @"files",
                @"items": items
            });
        }

        // Read-only timelapse list.

        if ([cmd isEqualToString:@"timelapses"]) {

            fnet_time_lapse_video_data_t *videos =
                nullptr;

            int count = 0;

            diag("HTTPS", "Timelapse list requested");
            int rc = fnet_getWanDevTimeLapseVideoList(
                clientId.c_str(),
                accessToken.c_str(),
                deviceId.c_str(),
                100, &videos, &count, 15000);
            diag("HTTPS", "Timelapse list result=" + std::to_string(rc));

            NSMutableArray *items =
                [NSMutableArray array];

            if (!rc && videos &&
                count >= 0 && count <= 100) {

                for (int i=0; i<count; ++i)
                    [items addObject:@{
                        @"name":
                            str(videos[i].fileName),
                        @"id": str(videos[i].jobId),
                        @"thumbnail": str(videos[i].thumbUrl),
                        @"available": @(
                            videos[i].videoUrl &&
                            *videos[i].videoUrl)
                    }];
            }

            if (videos)
                fnet_freeTimeLapseVideoList(
                    videos,count);

            return actionResult(@{
                @"rc": @(rc),
                @"kind": @"timelapses",
                @"items": items
            });
        }

        
        if ([cmd isEqualToString:@"download_video"]) {

            NSString *requested = q[@"id"];

            if (![requested isKindOfClass:
                    [NSString class]] ||
                !requested.length)
                return actionCode(
                    -1, @"Не выбран таймлапс");

            fnet_time_lapse_video_data_t *videos =
                nullptr;

            int count = 0;

            diag("HTTPS", "Timelapse list requested");
            int rc = fnet_getWanDevTimeLapseVideoList(
                clientId.c_str(),
                accessToken.c_str(),
                deviceId.c_str(),
                100, &videos, &count, 15000);
            diag("HTTPS", "Timelapse list result=" + std::to_string(rc));

            NSString *url = nil;
            NSString *name = nil;

            if (!rc && videos &&
                count >= 0 && count <= 100) {

                for (int i=0; i<count; ++i) {

                    if ([str(videos[i].jobId)
                            isEqualToString:requested]) {

                        url = str(videos[i].videoUrl);
                        name = str(videos[i].fileName);

                        break;
                    }
                }
            }

            if (videos)
                fnet_freeTimeLapseVideoList(
                    videos,count);

            if (rc || !url.length)
                return actionCode(
                    -1, @"Видео недоступно");

            NSURL *remote =
                [NSURL URLWithString:url];

            if (![remote.scheme.lowercaseString
                    isEqualToString:@"https"] ||
                !remote.host.length)
                return actionCode(
                    -1, @"Неподдерживаемый адрес видео");

            NSString *dir =
                [NSHomeDirectory()
                    stringByAppendingPathComponent:
                        @"Downloads/Flashforge"];

            NSFileManager *fm =
                [NSFileManager defaultManager];

            NSError *err = nil;

            if (![fm createDirectoryAtPath:dir
                withIntermediateDirectories:YES
                attributes:nil error:&err])
                return actionCode(
                    -1, @"Нет доступа к Downloads");

            NSString *base =
                name.lastPathComponent
                    .stringByDeletingPathExtension;

            if (!base.length)
                base = @"timelapse";

            if (base.length > 100)
                base = [base substringToIndex:100];

            NSString *unique =
                [[NSUUID UUID] UUIDString];

            NSString *filename =
                [NSString stringWithFormat:
                    @"%@-%@.mp4",
                    base, unique];

            NSString *path =
                [dir stringByAppendingPathComponent:
                    filename];

            NSString *partial =
                [path stringByAppendingString:
                    @".part"];

            diag("HTTPS", "Timelapse download requested");
            rc = fnet_downloadFileDisk(
                url.UTF8String,
                partial.UTF8String,
                nullptr, nullptr,
                10000, 300000);
            diag("HTTPS", "Timelapse download result=" + std::to_string(rc));

            if (rc) {

                [fm removeItemAtPath:partial
                    error:nil];

                return actionCode(
                    rc, @"Ошибка скачивания");
            }

            NSFileHandle *handle =
                [NSFileHandle
                    fileHandleForReadingAtPath:partial];

            NSData *head =
                [handle readDataOfLength:12];

            [handle closeFile];

            if (head.length < 12 ||
                memcmp(
                    (const char *)head.bytes+4,
                    "ftyp", 4) != 0) {

                [fm removeItemAtPath:partial
                    error:nil];

                return actionCode(
                    -1, @"Полученный файл не MP4");
            }

            if (![fm moveItemAtPath:partial
                    toPath:path error:&err]) {

                [fm removeItemAtPath:partial
                    error:nil];

                return actionCode(
                    -1, @"Не удалось сохранить видео");
            }

            if ([q[@"open"] boolValue]) {

                NSURL *local =
                    [NSURL fileURLWithPath:path];

                dispatch_async(
                    dispatch_get_main_queue(), ^{

                    [[NSWorkspace sharedWorkspace]
                        openURL:local];
                });
            }

            return actionResult(@{
                @"rc": @0,
                @"kind": @"download",
                @"message": @"Таймлапс сохранён",
                @"path": path
            });
        }

        if ([cmd isEqualToString:@"refresh"]) {

            int rc = refreshDetail();

            return actionCode(
                rc, rc ? @"Ошибка обновления"
                       : @"Состояние обновлено");
        }

        if (!online || !subscribed)
            return actionCode(
                -1, @"MQTT не готов");

        int rc = -1;

        if ([cmd isEqualToString:@"light"] ||
            [cmd isEqualToString:@"camera"]) {

            NSString *action = q[@"action"];

            if (![action isKindOfClass:
                    [NSString class]] ||
                ![@[@"open",@"close"]
                    containsObject:action])
                return actionCode(
                    -1, @"Неверное действие");

            if ([cmd isEqualToString:@"light"]) {

                fnet_light_ctrl_t w{};

                w.lightStatus = action.UTF8String;

                rc = sendControl(
                    FNET_CONN_WRITE_LIGHT_CTRL,
                    &w);

            } else {

                fnet_camera_stream_ctrl_t w{};

                w.action = action.UTF8String;

                rc = sendControl(
                    FNET_CONN_WRITE_CAMERA_STREAM_CTRL,
                    &w);
            }

        } else {

            // Refresh actual printer status before
            // changing materials or controlling a job.

            if (refreshDetail() != 0)
                return actionCode(
                    -1, @"Нет актуального состояния");

            NSDictionary *d = nil;
            std::string jid;

            {
                std::lock_guard<std::mutex>
                    lock(stateMutex);

                NSData *data = [NSData
                    dataWithBytes:snapshot.data()
                    length:snapshot.size()];

                d = [NSJSONSerialization
                    JSONObjectWithData:data
                    options:0 error:nullptr];

                jid = currentJobId;
            }

            NSString *status = d[@"status"];


            if ([cmd isEqualToString:@"temperature"]) {

                if (![@[@"ready", @"printing", @"pause"]
                        containsObject:status])
                    return actionCode(
                        -1,
                        @"Нагрев недоступен в текущем состоянии");

                if (![d[@"material_action"]
                        isKindOfClass:[NSNumber class]] ||
                    [d[@"material_action"] intValue] != 0)
                    return actionCode(
                        -1,
                        @"Выполняется операция с материалом");

                NSString *heater = q[@"heater"];
                NSNumber *value = q[@"target"];

                if (![heater isKindOfClass:[NSString class]] ||
                    ![value isKindOfClass:[NSNumber class]])
                    return actionCode(
                        -1, @"Некорректная температура");

                double target = value.doubleValue;

                if (!std::isfinite(target) ||
                    target < 0 ||
                    target != std::floor(target))
                    return actionCode(
                        -1, @"Некорректная температура");

                NSArray *heads = @[@"T1",@"T2",@"T3",@"T4"];

                NSUInteger index =
                    [heads indexOfObject:heater];

                double limit = 0;

                if (index != NSNotFound)
                    limit = 320;
                else if ([heater isEqualToString:@"bed"])
                    limit = 120;
                else if ([heater isEqualToString:@"chamber"])
                    limit = 65;
                else
                    return actionCode(
                        -1, @"Неизвестный нагреватель");

                if (target > limit)
                    return actionCode(
                        -1, @"Превышен допустимый предел");

                // Creator 5 protocol:
                // -200 = unchanged
                // Scalar heaters: -100 = off
                // Individual nozzles: 0 = off

                double nozzles[4] = {
                    -200, -200, -200, -200
                };

                fnet_temp_ctrl_t w{};

                w.platformTemp = -200;
                w.rightTemp = -200;
                w.leftTemp = -200;
                w.chamberTemp = -200;

                w.nozzlesTemp = nozzles;
                w.nozzlesCnt = 4;

                if (index != NSNotFound) {

                    nozzles[index] = target;

                } else if (
                    [heater isEqualToString:@"bed"]) {

                    w.platformTemp =
                        target == 0 ? -100 : target;

                } else {

                    w.chamberTemp =
                        target == 0 ? -100 : target;
                }

                diag("CMD",
                    std::string("Temperature request: ") +
                    heater.UTF8String +
                    " target=" +
                    std::to_string((int)target));

                int tempRc = sendControl(
                    FNET_CONN_WRITE_TEMP_CTRL, &w);

                diag("CMD",
                    "Temperature publish result=" +
                    std::to_string(tempRc));

                if (tempRc != 0)
                    return actionResult(@{
                        @"rc": @(tempRc),
                        @"kind": @"temperature",
                        @"heater": heater,
                        @"target": @(target),
                        @"confirmed": @NO,
                        @"message":
                            @"Команда не отправлена"
                    });


                // Release the worker immediately.
                // Confirmation is asynchronous.

                diag("CMD",
                    "Temperature published; "
                    "asynchronous confirmation");

                return actionResult(@{
                    @"rc": @0,
                    @"kind": @"temperature",
                    @"heater": heater,
                    @"target": @(target),
                    @"confirmed": @NO,
                    @"message": @"Команда отправлена"
                });

            }


            if ([cmd isEqualToString:@"material"]) {

                if (![status isEqualToString:@"ready"] ||
                    [d[@"material_action"] intValue] != 0)
                    return actionCode(
                        -1, @"Принтер занят");

                if (![q[@"slot"] isKindOfClass:
                        [NSNumber class]])
                    return actionCode(
                        -1, @"Неверная голова");

                int slot = [q[@"slot"] intValue];

                NSString *material = q[@"material"];
                NSString *color = q[@"color"];

                if (slot < 1 || slot > 4 ||
                    ![material isKindOfClass:
                        [NSString class]] ||
                    ![color isKindOfClass:
                        [NSString class]])
                    return actionCode(
                        -1, @"Неверный материал");

                if (![@[@"PLA",@"PETG",@"PLA-CF",@"PETG-CF",@"ABS",@"ASA",@"SILK",@"PET-CF",@"PAHT-CF",@"S-PAHT",@"S-Multi",@"PA-CF",@"HIPS",@"PVA",@"TPU-90A",@"TPU-95A",@"TPU-64D",@"BVOH",@"ASA-CF",@"ASA-GF",@"ABS-GF",@"PPA-CF",@"PPS-CF"]
                        containsObject:material])
                    return actionCode(
                        -1, @"Тип пока не проверен");

                if ([color rangeOfString:
                        @"^#[0-9a-fA-F]{6}$"
                        options:NSRegularExpressionSearch]
                        .location == NSNotFound)
                    return actionCode(
                        -1, @"Неверный цвет");

                fnet_matl_station_config_t w{};

                w.slotId = slot;
                w.materialName =
                    material.UTF8String;
                w.materialColor =
                    color.UTF8String;

                rc = sendControl(
                    FNET_CONN_WRITE_MATL_STATION_CONFIG,
                    &w);

            } else if ([cmd isEqualToString:@"job"]) {

                NSString *action = q[@"action"];

                if (jid.empty() ||
                    ![action isKindOfClass:
                        [NSString class]])
                    return actionCode(
                        -1, @"Нет активного задания");

                bool permitted =
                    ([action isEqualToString:@"pause"] &&
                     [status isEqualToString:@"printing"])
                    ||
                    ([action isEqualToString:@"continue"] &&
                     [status isEqualToString:@"pause"])
                    ||
                    ([action isEqualToString:@"cancel"] &&
                     [@[@"printing",@"pause",@"heating"]
                        containsObject:status]);

                if (!permitted)
                    return actionCode(
                        -1, @"Недоступно в текущем состоянии");

                fnet_job_ctrl_t w{};

                w.jobId = jid.c_str();
                w.action = action.UTF8String;

                rc = sendControl(
                    FNET_CONN_WRITE_JOB_CTRL,
                    &w);

            } else {

                return actionCode(
                    -1, @"Команда пока не реализована");
            }
        }

        return actionCode(
            rc,
            rc ? @"Команда отклонена библиотекой"
               : @"Команда отправлена. Ожидание телеметрии");
    }
}


// Active MQTT telemetry.
// Executed by the existing cloud worker.
// No additional thread or connection.

static std::atomic<int> ff515PollMs{1000};

extern "C" int ff515_set_mqtt_interval(int ms)
{
    if (ms != 500 && ms != 1000 && ms != 2000 && ms != 5000)
        return -1;
    int old = ff515PollMs.exchange(ms);
    if (old != ms)
        diag("MQTT", "Detail poll interval=" + std::to_string(ms) + " ms");
    return 0;
}

extern "C" int ff515_get_mqtt_interval()
{
    return ff515PollMs.load();
}

extern "C" int ff_tick()
{
    int rc = ff58OriginalTick();

    if (rc != 0)
        return rc;

    if (!authenticated ||
        !online ||
        !subscribed ||
        cancelled ||
        !connection ||
        deviceTopic.empty())
        return 0;

    using Clock = std::chrono::steady_clock;

    static auto last = Clock::time_point::min();

    static unsigned int sent = 0;
    static int previousRc = 99999;

    auto current = Clock::now();

    const int interval = previousRc == 0 ? ff515PollMs.load() : 5000;
    if (last != Clock::time_point::min() &&
        current - last < std::chrono::milliseconds(interval))
        return 0;

    fnet_conn_write_data_t w{};

    w.type = FNET_CONN_WRITE_UPDATE_DETAIL;
    w.data = nullptr;
    w.topic = deviceTopic.c_str();
    w.qos = 1;

    int pollRc = fnet_connectionSend(
        connection, &w
    );

    last = Clock::now();

    if (pollRc == 0)
        ++sent;

    if (pollRc != previousRc ||
        (pollRc == 0 && sent % 10 == 0)) {

        diag("MQTT",
            "Active detail request; result=" +
            std::to_string(pollRc) +
            "; requests=" +
            std::to_string(sent));

        previousRc = pollRc;
    }

    return 0;
}
