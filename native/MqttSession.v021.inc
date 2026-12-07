struct NativeConnection;
static void handleLiveMessage(
    NativeConnection *,
    const void *,
    int,
    const char *,
    int);
#include <thread>
#include <set>

#include <mutex>
#include <atomic>
#include <chrono>
#include <memory>
#include <vector>
#include <cstring>
#include <cstdlib>

struct BrokerConfig {
    std::string host, user, pass, clientId;
};

static std::mutex configMutex;
static BrokerConfig brokerConfig;

struct NativeConnection {
    BrokerConfig config;
    fnet_conn_settings_t settings{};
    MQTTClient client = nullptr;
    std::atomic<bool> stopping{false};
    std::atomic<bool> online{false};
    std::mutex ioMutex;
    std::atomic<long long> manualReadyAtMs{0};

    std::set<std::string> subscriptions;
    std::mutex stopMutex;
    std::thread worker;
};

extern "C" void fnet_freeMqttConfig(fnet_mqtt_config_t *cfg) {
    if (!cfg) return;
    free(cfg->userTopic);
    if (cfg->commonTopics) {
        for (int i = 0; i < cfg->commonTopicCnt; ++i)
            free(cfg->commonTopics[i]);
        free(cfg->commonTopics);
    }
    free(cfg);
}

extern "C" int fnet_getMqttConfig(
    const char *clientId,
    const char *accessToken,
    fnet_mqtt_config_t **out,
    int timeout
) {
    if (!out) return FNET_INVALID_PARAMETER;
    *out = nullptr;
    if (!clientId || !*clientId ||
        !accessToken || !*accessToken ||
        strpbrk(accessToken, "\r\n") ||
        strpbrk(clientId, "\r\n"))
        return FNET_INVALID_PARAMETER;

    @autoreleasepool {
        std::string body;
        long status = 0;
        auto rc = requestProfile(
            accessToken,
            timeout > 0 ? timeout : 15000,
            body, status, nullptr, MQTT_URL, clientId
        );

        fprintf(stderr, "[MQTT] Config HTTP %ld; curl %d\n",
                status, int(rc));

        if (rc != CURLE_OK) return FNET_ERROR;
        if (status == 401) return FNET_UNAUTHORIZED;
        if (status != 200) return FNET_ERROR;

        id root = [NSJSONSerialization
            JSONObjectWithData:[NSData
                dataWithBytes:body.data()
                length:body.size()]
            options:0 error:nullptr];

        if (![root isKindOfClass:[NSDictionary class]])
            return FNET_ERROR;

        id code = root[@"code"];
        if (![code isKindOfClass:[NSNumber class]] ||
            [code intValue] != 0)
            return FNET_ERROR;

        id data = root[@"data"];
        if (![data isKindOfClass:[NSDictionary class]])
            return FNET_ERROR;

        NSString *host = data[@"server"];
        NSString *user = data[@"username"];
        NSString *pass = data[@"password"];
        NSString *topic = data[@"uTopic"];
        NSArray *common = data[@"commonTopics"];

        for (id value in @[host ?: [NSNull null],
                          user ?: [NSNull null],
                          pass ?: [NSNull null],
                          topic ?: [NSNull null]]) {
            if (![value isKindOfClass:[NSString class]] ||
                [value length] == 0)
                return FNET_ERROR;
        }

        if (![host isEqualToString:@"mqtt.voxelshare.com"])
            return FNET_ERROR;

        if (![common isKindOfClass:[NSArray class]] ||
            [common count] > 1000)
            return FNET_ERROR;

        for (id item in common)
            if (![item isKindOfClass:[NSString class]] ||
                [item length] == 0)
                return FNET_ERROR;

        auto *cfg = static_cast<fnet_mqtt_config_t *>(
            calloc(1, sizeof(fnet_mqtt_config_t)));

        if (!cfg) return FNET_ERROR;

        cfg->userTopic = strdup([topic UTF8String]);
        cfg->commonTopicCnt = int([common count]);

        if (cfg->commonTopicCnt)
            cfg->commonTopics = static_cast<char **>(
                calloc(cfg->commonTopicCnt, sizeof(char *)));

        if (!cfg->userTopic ||
            (cfg->commonTopicCnt && !cfg->commonTopics)) {
            fnet_freeMqttConfig(cfg);
            return FNET_ERROR;
        }

        for (int i = 0; i < cfg->commonTopicCnt; ++i) {
            cfg->commonTopics[i] =
                strdup([common[i] UTF8String]);
            if (!cfg->commonTopics[i]) {
                fnet_freeMqttConfig(cfg);
                return FNET_ERROR;
            }
        }

        {
            std::lock_guard<std::mutex> lock(configMutex);
            brokerConfig = {
                [host UTF8String],
                [user UTF8String],
                [pass UTF8String],
                clientId
            };
        }

        *out = cfg;

        fprintf(stderr,
            "[MQTT] Config PASSED; common topics: %d\n",
            cfg->commonTopicCnt);

        return FNET_OK;
    }
}


static bool trace18Enabled()
{
    const char *level = getenv(
        "FLASHNETWORK_LOG_LEVEL"
    );

    return level &&
        (!strcmp(level, "TRACE") ||
         !strcmp(level, "DEBUG"));
}

static void trace18Snapshot(NSDictionary *obj)
{
    if (![obj isKindOfClass:
        [NSDictionary class]]) return;

    NSMutableDictionary *safe =
        [NSMutableDictionary dictionary];

    NSArray *numericKeys = @[
        @"progress",
        @"printLayer",
        @"targetLayer",
        @"duration",
        @"estimateTime",
        @"platformCurTemperature",
        @"platformTargetTemperature",
        @"chamberTemperature",
        @"chamberTemp",
        @"chamberTargetTemperature",
        @"currentSpeed",
        @"entiretySpeed",
        @"coolingFan",
        @"coolingLeftFan",
        @"chamberFan",
        @"percentage",
        @"nozzleCount"
    ];

    for (NSString *key in numericKeys) {
        id value = obj[key];

        if ([value isKindOfClass:
            [NSNumber class]]) {
            safe[key] = value;
        }
    }

    for (NSString *key in @[
        @"nozzleTemps",
        @"nozzleTargetTemps"
    ]) {
        id value = obj[key];

        if (![value isKindOfClass:
            [NSArray class]]) continue;

        if ([value count] > 4) continue;

        bool valid = true;

        for (id item in value) {
            if (![item isKindOfClass:
                [NSNumber class]]) {
                valid = false;
                break;
            }
        }

        if (valid) safe[key] = value;
    }

    id status = obj[@"status"];

    NSArray *knownStates = @[
        @"ready", @"busy",
        @"calibrate_doing",
        @"heating", @"printing",
        @"pausing", @"pause",
        @"canceling", @"cancel",
        @"completed", @"error"
    ];

    if ([knownStates containsObject:
        status ?: [NSNull null]]) {
        safe[@"status"] = status;
    }

    if (!safe.count) return;

    NSData *encoded =
        [NSJSONSerialization
            dataWithJSONObject:safe
            options:0 error:nullptr];

    if (!encoded) return;

    NSString *json =
        [[NSString alloc]
            initWithData:encoded
            encoding:NSUTF8StringEncoding];

    if (json) {
        fprintf(stderr,
            "[TRACE STATE] %.3f %s\n",
            [[NSDate date]
                timeIntervalSince1970],
            [json UTF8String]);

        fflush(stderr);
    }

#if !__has_feature(objc_arc)
    [json release];
#endif
}

static void trace18Receive(
    const void *payload, int length)
{
    if (!trace18Enabled() ||
        !payload || length <= 0 ||
        length > 1024 * 1024) return;

    @autoreleasepool {
        id root = [NSJSONSerialization
            JSONObjectWithData:
                [NSData dataWithBytes:payload
                length:length]
            options:0 error:nullptr];

        if (![root isKindOfClass:
            [NSDictionary class]]) return;

        id p = root[@"payload"];

        if (![p isKindOfClass:
            [NSDictionary class]]) return;

        trace18Snapshot(p);

        id data = p[@"data"];

        if ([data isKindOfClass:
            [NSDictionary class]]) {
            trace18Snapshot(data);
        }

        if ([data isKindOfClass:
            [NSArray class]]) {

            int count = 0;

            for (id obj in data) {
                if (++count > 16) break;

                trace18Snapshot(obj);
            }
        }
    }
}

static void job21Observe(
    const char *, const char *, const char *);

static void job21Invalidate();

static void runNativeConnection(
    NativeConnection *c)
{
    std::string uri =
        "ws://" + c->config.host +
        ":8083/mqtt";

    int retryDelay = 1;

    while (!c->stopping) {

        int rc = MQTTCLIENT_FAILURE;

        {
            std::lock_guard<std::mutex>
                lock(c->ioMutex);

            rc = MQTTClient_create(
                &c->client,
                uri.c_str(),
                c->config.clientId.c_str(),
                MQTTCLIENT_PERSISTENCE_NONE,
                nullptr
            );

            if (rc == MQTTCLIENT_SUCCESS) {

                MQTTClient_connectOptions opt =
                    MQTTClient_connectOptions_initializer;

                opt.username =
                    c->config.user.c_str();

                opt.password =
                    c->config.pass.c_str();

                opt.connectTimeout = 10;
                opt.keepAliveInterval = 30;
                opt.cleansession = 1;
                opt.MQTTVersion =
                    MQTTVERSION_3_1_1;

                rc = MQTTClient_connect(
                    c->client, &opt
                );
            }

            fprintf(stderr,
                "[MQTT] Connect: %d\n", rc);

            if (rc == MQTTCLIENT_SUCCESS &&
                !c->stopping) {

                for (const auto &topic :
                    c->subscriptions) {

                    rc = MQTTClient_subscribe(
                        c->client,
                        topic.c_str(), 1
                    );

                    if (rc != MQTTCLIENT_SUCCESS)
                        break;
                }
            }

            if (rc == MQTTCLIENT_SUCCESS &&
                !c->stopping) {

                c->online = true;

                fprintf(stderr,
                    "[MQTT] ONLINE; restored=%zu\n",
                    c->subscriptions.size());
            }
        }

        if (c->online && !c->stopping) {

            retryDelay = 1;

            if (c->settings.statusCallback) {
                c->settings.statusCallback(
                    FNET_CONN_STATUS_CONNECTED,
                    c->settings.statusCallbackData
                );
            }

            while (!c->stopping) {

                char *topic = nullptr;
                int topicLen = 0;

                MQTTClient_message *message =
                    nullptr;

                {
                    std::lock_guard<std::mutex>
                        lock(c->ioMutex);

                    if (!c->client ||
                        !MQTTClient_isConnected(
                            c->client)) {
                        break;
                    }

                    rc = MQTTClient_receive(
                        c->client,
                        &topic,
                        &topicLen,
                        &message,
                        200
                    );
                }

                // Callbacks outside ioMutex.
                if (message) {

                    if (!c->stopping) {

                        trace18Receive(
                            message->payload,
                            message->payloadlen
                        );

                        handleLiveMessage(
                            c,
                            message->payload,
                            message->payloadlen,
                            topic,
                            topicLen
                        );
                    }

                    MQTTClient_freeMessage(
                        &message
                    );
                }

                if (topic)
                    MQTTClient_free(topic);

                if (rc != MQTTCLIENT_SUCCESS)
                    break;

                std::this_thread::sleep_for(
                    std::chrono::milliseconds(20)
                );
            }
        }

        c->manualReadyAtMs = 0;
        bool wasOnline = c->online.exchange(false);
        job21Invalidate();

        {
            std::lock_guard<std::mutex>
                lock(c->ioMutex);

            if (c->client) {

                if (MQTTClient_isConnected(
                    c->client)) {

                    MQTTClient_disconnect(
                        c->client, 1000
                    );
                }

                MQTTClient_destroy(
                    &c->client
                );
            }
        }

        fprintf(stderr, "[MQTT] OFFLINE\n");

        if (c->stopping) break;

        if (wasOnline &&
            c->settings.statusCallback) {

            c->settings.statusCallback(
                FNET_CONN_STATUS_DISCONNECTED,
                c->settings.statusCallbackData
            );
        }

        fprintf(stderr,
            "[MQTT] Reconnect in %d seconds\n",
            retryDelay);

        for (int i = 0;
             i < retryDelay * 10 &&
             !c->stopping; ++i) {

            std::this_thread::sleep_for(
                std::chrono::milliseconds(100)
            );
        }

        retryDelay =
            retryDelay < 16 ?
            retryDelay * 2 : 30;
    }
}

extern "C" int fnet_createConnection(
    void **out,
    const fnet_conn_settings_t *settings
) {
    if (!out) return FNET_INVALID_PARAMETER;
    *out = nullptr;

    if (!settings || !settings->clientId)
        return FNET_INVALID_PARAMETER;

    try {
        auto c = std::make_unique<NativeConnection>();

        {
            std::lock_guard<std::mutex> lock(configMutex);
            if (brokerConfig.clientId != settings->clientId ||
                brokerConfig.host.empty())
                return FNET_ERROR;

            c->config = brokerConfig;
        }

        c->settings = *settings;
        c->settings.clientId = c->config.clientId.c_str();

        c->worker = std::thread(runNativeConnection, c.get());
        *out = c.release();

        return FNET_OK;
    } catch (...) {
        return FNET_ERROR;
    }
}

extern "C" void fnet_connectionStop(void *ptr) {
    auto *c = static_cast<NativeConnection *>(ptr);
    if (!c) return;

    std::lock_guard<std::mutex> lock(c->stopMutex);
    c->stopping = true;

    if (c->worker.joinable())
        c->worker.join();
}

extern "C" void fnet_freeConnection(void *ptr) {
    if (!ptr) return;
    fnet_connectionStop(ptr);
    delete static_cast<NativeConnection *>(ptr);
}

static int changeSubscription(
    void *ptr,
    const fnet_conn_subscribe_data_t *data,
    bool subscribe
) {
    auto *c = static_cast<NativeConnection *>(ptr);

    if (!c || !data || !data->topics ||
        data->topicCnt < 1 || data->topicCnt > 100)
        return FNET_INVALID_PARAMETER;

    std::lock_guard<std::mutex> lock(c->ioMutex);

    if (c->stopping || !c->online || !c->client)
        return FNET_ERROR;

    for (int i = 0; i < data->topicCnt; ++i) {
        if (!data->topics[i] || !*data->topics[i])
            return FNET_INVALID_PARAMETER;

        int rc = subscribe
            ? MQTTClient_subscribe(c->client, data->topics[i], 1)
            : MQTTClient_unsubscribe(c->client, data->topics[i]);

        fprintf(stderr, "[MQTT] %s: %d\n",
                subscribe ? "Subscribe" : "Unsubscribe", rc);

        if (rc != MQTTCLIENT_SUCCESS)
            return FNET_ERROR;

        if (subscribe) {
            c->subscriptions.insert(
                data->topics[i]);
        } else {
            c->subscriptions.erase(
                data->topics[i]);
        }
    }

    return FNET_OK;
}

extern "C" int fnet_connectionSubscribe(
    void *conn,
    const fnet_conn_subscribe_data_t *data
) {
    return changeSubscription(conn, data, true);
}

extern "C" int fnet_connectionUnsubscribe(
    void *conn,
    const fnet_conn_subscribe_data_t *data
) {
    return changeSubscription(conn, data, false);
}
