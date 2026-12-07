#define fnet_wanDevSendGcodeClound legacy014_fnet_wanDevSendGcodeClound
#define fnet_freeCloundGcodeData legacy014_fnet_freeCloundGcodeData
#define fnet_wanDevAddCloundJob legacy014_fnet_wanDevAddCloundJob
#define fnet_getWanDevProductDetail readWanDetailV013
#define fnet_connectionSend legacyConnectionSend
#define fnet_getWanDevList wanGetDevListOriginal
#import <Foundation/Foundation.h>
#include "FlashNetwork.h"
#include <curl/curl.h>
#include <string>
#include <cstdlib>
#include <cstring>
#include <cstdio>
#include <climits>

static size_t receiveData(
    char *ptr, size_t size,
    size_t count, void *context
) {
    auto &body =
        *static_cast<std::string *>(context);

    constexpr size_t limit = 4 * 1024 * 1024;

    if (size && count > limit / size)
        return 0;

    size_t bytes = size * count;

    if (bytes > limit - body.size())
        return 0;

    try {
        body.append(ptr, bytes);
        return bytes;
    } catch (...) {
        return 0;
    }
}

static CURLcode requestProfile(
    const char *token,
    int timeout,
    std::string &body,
    long &status,
    const char *postBody = nullptr,
    const char *getUrl = nullptr,
    const char *clientId = nullptr
) {
    static const CURLcode initialized =
        curl_global_init(CURL_GLOBAL_DEFAULT);

    if (initialized != CURLE_OK)
        return initialized;

    CURL *curl = curl_easy_init();

    if (!curl)
        return CURLE_FAILED_INIT;

    struct curl_slist *headers = nullptr;

    headers = curl_slist_append(
        headers, "Accept: application/json"
    );

    if (token) {
        std::string auth =
            std::string("Authorization: Bearer ") + token;

        auto *next = curl_slist_append(
            headers, auth.c_str()
        );

        if (!next) {
            curl_slist_free_all(headers);
            curl_easy_cleanup(curl);
            return CURLE_OUT_OF_MEMORY;
        }

        headers = next;
    }

    if (postBody) {
        auto *next = curl_slist_append(
            headers, "Content-Type: application/json");

        if (!next) {
            curl_slist_free_all(headers);
            curl_easy_cleanup(curl);
            return CURLE_OUT_OF_MEMORY;
        }

        headers = next;

        curl_easy_setopt(curl, CURLOPT_URL,
            "https://api.voxelshare.com"
            "/api/v2/external/shop-center/apps/user_relation");

        curl_easy_setopt(curl, CURLOPT_POST, 1L);
        curl_easy_setopt(curl, CURLOPT_POSTFIELDS, postBody);
    } else {
        curl_easy_setopt(curl, CURLOPT_URL,
            "https://api.voxelshare.com"
            "/api/v3/creator/self/profile");
    }

    if (getUrl && !postBody)
        curl_easy_setopt(curl, CURLOPT_URL, getUrl);


    if (getUrl && clientId) {
        std::string clientHeader =
            std::string("clientId: ") + clientId;

        const char *extraHeaders[] = {
            "clientType: pc",
            clientHeader.c_str()
        };

        for (const char *header : extraHeaders) {
            auto *next =
                curl_slist_append(headers, header);

            if (!next) {
                curl_slist_free_all(headers);
                curl_easy_cleanup(curl);
                return CURLE_OUT_OF_MEMORY;
            }

            headers = next;
        }

        fprintf(stderr,
            "[MQTT] clientType=pc; clientId attached\n");
    }

    curl_easy_setopt(curl,
        CURLOPT_HTTPHEADER, headers);

    curl_easy_setopt(curl,
        CURLOPT_USERAGENT,
        "FlashNetwork-ARM64/0.2");

    curl_easy_setopt(curl,
        CURLOPT_WRITEFUNCTION, receiveData);

    curl_easy_setopt(curl,
        CURLOPT_WRITEDATA, &body);

    curl_easy_setopt(curl,
        CURLOPT_TIMEOUT_MS,
        static_cast<long>(timeout));

    curl_easy_setopt(curl,
        CURLOPT_NOSIGNAL, 1L);

    curl_easy_setopt(curl,
        CURLOPT_SSL_VERIFYPEER, 1L);

    curl_easy_setopt(curl,
        CURLOPT_SSL_VERIFYHOST, 2L);

    curl_easy_setopt(curl,
        CURLOPT_FOLLOWLOCATION, 0L);

    CURLcode result = curl_easy_perform(curl);

    curl_easy_getinfo(
        curl, CURLINFO_RESPONSE_CODE, &status
    );

    curl_slist_free_all(headers);
    curl_easy_cleanup(curl);

    return result;
}

static NSString *stringValue(id value) {
    if ([value isKindOfClass:[NSString class]])
        return value;

    if ([value isKindOfClass:[NSNumber class]])
        return [value stringValue];

    return @"";
}

static NSString *firstValue(
    NSDictionary *data,
    NSArray *keys
) {
    for (NSString *key in keys) {
        NSString *value =
            stringValue([data objectForKey:key]);

        if ([value length] > 0)
            return value;
    }

    return @"";
}

extern "C" void fnet_freeUserProfile(
    fnet_user_profile_t *profile
) {
    if (!profile) return;

    free(profile->uid);
    free(profile->nickname);
    free(profile->headImgUrl);
    free(profile->email);
    free(profile);
}

static int parseProfile(
    const std::string &body,
    fnet_user_profile_t **profile
) {
    @autoreleasepool {
        NSData *bytes = [NSData
            dataWithBytes:body.data()
            length:body.size()];

        id root = [NSJSONSerialization
            JSONObjectWithData:bytes
            options:0
            error:nullptr];

        if (![root isKindOfClass:
                [NSDictionary class]])
            return FNET_ERROR;

        if (![stringValue(
                [root objectForKey:@"code"])
                isEqualToString:@"0"])
            return FNET_ERROR;

        id data = [root objectForKey:@"data"];

        if (![data isKindOfClass:
                [NSDictionary class]])
            return FNET_ERROR;

        NSString *uid = firstValue(
            data, @[@"uid", @"userId",
                    @"user_id", @"id"]);

        NSString *nickname = firstValue(
            data, @[@"nickname", @"nickName",
                    @"name", @"username"]);

        NSString *email = firstValue(
            data, @[@"email", @"mail"]);

        NSString *avatar = firstValue(
            data, @[@"headImgUrl", @"avatarUrl"]);

        id avatarObject =
            [data objectForKey:@"avatar"];

        if ([avatar length] == 0) {
            if ([avatarObject isKindOfClass:
                    [NSDictionary class]]) {
                avatar = stringValue(
                    [avatarObject objectForKey:@"url"]);
            } else {
                avatar = stringValue(avatarObject);
            }
        }

        if ([uid length] == 0 ||
            [email length] == 0)
            return FNET_ERROR;

        auto *p = static_cast<fnet_user_profile_t *>(
            calloc(1, sizeof(fnet_user_profile_t))
        );

        if (!p) return FNET_ERROR;

        p->uid = strdup([uid UTF8String]);
        p->nickname = strdup([nickname UTF8String]);
        p->headImgUrl = strdup([avatar UTF8String]);
        p->email = strdup([email UTF8String]);

        if (!p->uid || !p->nickname ||
            !p->headImgUrl || !p->email) {
            fnet_freeUserProfile(p);
            return FNET_ERROR;
        }

        *profile = p;

        return FNET_OK;
    }
}

extern "C" int fnet_getUserProfile(
    const char *accessToken,
    fnet_user_profile_t **profile,
    int msTimeout
) {
    if (!profile)
        return FNET_INVALID_PARAMETER;

    *profile = nullptr;

    if (!accessToken || !*accessToken ||
        strchr(accessToken, '\r') ||
        strchr(accessToken, '\n'))
        return FNET_INVALID_PARAMETER;

    std::string body;
    long status = 0;

    CURLcode result = requestProfile(
        accessToken,
        msTimeout > 0 ? msTimeout : 15000,
        body, status
    );

    fprintf(stderr,
        "[FlashNetwork ARM64] Profile HTTP %ld; curl %d\n",
        status, static_cast<int>(result));

    if (result == CURLE_OPERATION_TIMEDOUT)
        return FNET_TIMEOUT;

    if (result != CURLE_OK)
        return FNET_ERROR;

    if (status == 401)
        return FNET_UNAUTHORIZED;

    if (status != 200)
        return FNET_ERROR;

    int parsed = parseProfile(body, profile);

    fprintf(stderr,
        "[FlashNetwork ARM64] Profile parse: %d\n",
        parsed);

    return parsed;
}

#ifdef FNET_PROFILE_TEST
int main() {
    fnet_user_profile_t *profile = nullptr;

    int result = parseProfile(
        R"({"code":0,"data":{
            "userId":12345,
            "nickname":"Test",
            "email":"test@example.com",
            "avatar":{"url":"https://example.com/a.png"}
        }})",
        &profile
    );

    if (result != FNET_OK || !profile)
        return 1;

    bool valid =
        strcmp(profile->uid, "12345") == 0 &&
        strcmp(profile->nickname, "Test") == 0;

    fnet_freeUserProfile(profile);

    if (!valid) return 2;

    puts("Profile JSON parser: PASSED");

    std::string body;
    long status = 0;

    CURLcode networkResult =
        requestProfile(nullptr, 15000, body, status);

    printf("HTTPS test: curl=%d HTTP=%ld\n",
        static_cast<int>(networkResult), status);

    return 0;
}
#endif

extern "C" int fnet_bindAccountRelp(
    const char *clientId,
    const char *accessToken,
    const char *email,
    fnet_bind_account_relp_result_t **bindResult,
    int msTimeout
) {
    if (!bindResult)
        return FNET_INVALID_PARAMETER;

    *bindResult = nullptr;

    if (!accessToken || !*accessToken ||
        !email || !*email ||
        strchr(accessToken, '\r') ||
        strchr(accessToken, '\n'))
        return FNET_INVALID_PARAMETER;

    try {
        @autoreleasepool {
            NSString *address =
                [NSString stringWithUTF8String:email];

            if (!address)
                return FNET_INVALID_PARAMETER;

            NSData *payload =
                [NSJSONSerialization
                    dataWithJSONObject:@{@"email":address}
                    options:0
                    error:nullptr];

            if (!payload)
                return FNET_ERROR;

            std::string post(
                static_cast<const char *>([payload bytes]),
                [payload length]
            );

            std::string body;
            long status = 0;

            CURLcode result = requestProfile(
                accessToken,
                msTimeout > 0 ? msTimeout : 15000,
                body, status, post.c_str()
            );

            fprintf(stderr,
                "[FlashNetwork ARM64] Account relation HTTP %ld; curl %d\n",
                status, static_cast<int>(result));

            if (result == CURLE_OPERATION_TIMEDOUT)
                return FNET_TIMEOUT;

            if (result != CURLE_OK)
                return FNET_ERROR;

            if (status == 401)
                return FNET_UNAUTHORIZED;

            if (status != 200)
                return FNET_ERROR;

            NSData *bytes = [NSData
                dataWithBytes:body.data()
                length:body.size()];

            id root = [NSJSONSerialization
                JSONObjectWithData:bytes
                options:0
                error:nullptr];

            if (![root isKindOfClass:
                    [NSDictionary class]])
                return FNET_ERROR;

            if (![stringValue(
                    [root objectForKey:@"code"])
                    isEqualToString:@"0"])
                return FNET_ERROR;

            id data = [root objectForKey:@"data"];

            if (![data isKindOfClass:
                    [NSDictionary class]])
                return FNET_ERROR;

            id rewards = [data objectForKey:@"rewards_3d"];

            if (![rewards isKindOfClass:
                    [NSNumber class]])
                return FNET_ERROR;

            auto *p = static_cast<
                fnet_bind_account_relp_result_t *>(
                calloc(1, sizeof(
                    fnet_bind_account_relp_result_t))
            );

            if (!p)
                return FNET_ERROR;

            p->showUserPoints =
                [rewards boolValue] ? 1 : 0;

            *bindResult = p;

            fprintf(stderr,
                "[FlashNetwork ARM64] Account relation: PASSED\n");

            return FNET_OK;
        }
    } catch (...) {
        return FNET_ERROR;
    }
}

extern "C" void fnet_freeBindAccountRelpResult(
    fnet_bind_account_relp_result_t *result
) {
    free(result);
}

static const char *MQTT_URL = "https://api.voxelshare.com/api/v2/external/truck/device/mqtt/config";

#include <atomic>


#include <MQTTClient.h>
#include <unistd.h>



#include "MqttSession.v021.inc"


#include "WanDevices.v09.inc"

#include "TokenRefresh.v091.inc"

#include "VirtualPrinter.v0101.inc"

#undef fnet_getWanDevList
#include "WanModelCache.v0111.inc"
#include "WanDetails.v0112.inc"

#include "LiveTelemetry.v021.inc"

#undef fnet_connectionSend
#undef fnet_getWanDevProductDetail
#include "JobCommon.v025.inc"

#define fnet_connectionSend v17ConnectionSend
#define fnet_connectionSendMulti v17ConnectionSendMulti

#include "DeviceControl.v024.inc"

#undef fnet_connectionSend
#undef fnet_connectionSendMulti

#include "ControlExtension.v024.inc"


#undef fnet_wanDevSendGcodeClound
#undef fnet_freeCloundGcodeData
#undef fnet_wanDevAddCloundJob
#include "CloudUpload.v021.inc"

#include "CloudRead.v016.inc"

#include "CloudDownload.v016.inc"
