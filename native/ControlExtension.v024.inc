#include "ManualControl.v020.inc"

extern "C" int fnet_connectionSend(
    void *ptr,
    const fnet_conn_write_data_t *w)
{
    if (!ptr || !w ||
        !w->topic || !*w->topic)
        return FNET_INVALID_PARAMETER;

    // Temperature uses the validated v024 dispatcher.
    // Other manual commands retain their existing restrictions.
    if (w->type != FNET_CONN_WRITE_TEMP_CTRL &&
        manual19Supported(w->type))
        return manual19Send(ptr, w);

    if (w->type == FNET_CONN_WRITE_TEMP_CTRL) {

        fprintf(stderr,
            "[ROUTE v024] Temperature -> validated dispatcher\n");

        return v17ConnectionSend(ptr, w);
    }

    if (w->type !=
        FNET_CONN_WRITE_UPDATE_DETAIL)
        return v17ConnectionSend(ptr, w);

    auto *c =
        static_cast<NativeConnection *>(ptr);

    static const char json[] =
        "{\"cmd\":\"deviceUpdateDetail_cmd\","
        "\"args\":{}}";

    std::lock_guard<std::mutex>
        lock(c->ioMutex);

    if (c->stopping ||
        !c->online ||
        !c->client ||
        !MQTTClient_isConnected(c->client))
        return FNET_ERROR;

    MQTTClient_message msg =
        MQTTClient_message_initializer;

    msg.payload = const_cast<char *>(json);
    msg.payloadlen = sizeof(json) - 1;
    msg.qos = 1;
    msg.retained = 0;

    MQTTClient_deliveryToken token = 0;

    int rc = MQTTClient_publishMessage(
        c->client, w->topic, &msg, &token
    );

    fprintf(stderr,
        "[UPDATE DETAIL TX] result=%d\n", rc);

    return rc == MQTTCLIENT_SUCCESS ?
        FNET_OK : FNET_ERROR;
}

extern "C" int fnet_connectionSendMulti(
    void *ptr,
    const fnet_conn_write_multi_data_t *w,
    fnet_conn_write_multi_result_t **out)
{
    if (!out)
        return FNET_INVALID_PARAMETER;

    *out = nullptr;

    if (!ptr || !w)
        return FNET_INVALID_PARAMETER;

    if (manual19Supported(w->type))
        return manual19SendMulti(ptr, w, out);

    if (w->type !=
        FNET_CONN_WRITE_UPDATE_DETAIL)
        return v17ConnectionSendMulti(
            ptr, w, out);

    if (!w->topics ||
        w->topicCnt < 1 ||
        w->topicCnt > 100)
        return FNET_INVALID_PARAMETER;

    for (int i = 0; i < w->topicCnt; ++i) {
        if (!w->topics[i] ||
            !*w->topics[i])
            return FNET_INVALID_PARAMETER;
    }

    auto *result =
        static_cast<
            fnet_conn_write_multi_result_t *>(
            calloc(1, sizeof(
                fnet_conn_write_multi_result_t
            ))
        );

    if (!result) return FNET_ERROR;

    result->failedIndices =
        static_cast<int *>(
            calloc(w->topicCnt, sizeof(int))
        );

    if (!result->failedIndices) {
        free(result);
        return FNET_ERROR;
    }

    for (int i = 0; i < w->topicCnt; ++i) {

        fnet_conn_write_data_t single{};

        single.type = w->type;
        single.data = nullptr;
        single.topic = w->topics[i];
        single.qos = w->qos;

        int rc = fnet_connectionSend(
            ptr, &single);

        if (rc != FNET_OK) {
            result->failedIndices[
                result->failedCnt++
            ] = i;
        }
    }

    *out = result;

    fprintf(stderr,
        "[UPDATE DETAIL MULTI] failed=%d\n",
        result->failedCnt);

    return FNET_OK;
}


extern "C" int flashnetwork_v024_route_selftest()
{
    @autoreleasepool {

        // A disconnected local object.
        // No real printer, socket or cloud session.

        NativeConnection connection{};

        double nozzles[4] = {
            321, -200, -200, -200
        };

        fnet_temp_ctrl_t temp{};

        temp.platformTemp = -200;
        temp.rightTemp = -200;
        temp.leftTemp = -200;
        temp.chamberTemp = -200;

        temp.nozzlesTemp = nozzles;
        temp.nozzlesCnt = 4;

        fnet_conn_write_data_t w{};

        w.type = FNET_CONN_WRITE_TEMP_CTRL;
        w.data = &temp;
        w.topic = "offline-selftest";
        w.qos = 1;

        int rc = fnet_connectionSend(
            &connection, &w
        );

        bool ok = rc == -2203;

        fprintf(stderr,
            "[ROUTE TEST] Public temperature dispatch: "
            "%s; rc=%d; expected=-2203\n",
            ok ? "PASSED" : "FAILED", rc);

        return ok ? 0 : 1;
    }
}
