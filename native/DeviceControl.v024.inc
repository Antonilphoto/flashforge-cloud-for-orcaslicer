
#include <cmath>

static bool ff22Integer(double value)
{
    return std::isfinite(value) &&
           value == std::floor(value);
}

static NSDictionary *ff22TemperaturePacket(
    const fnet_temp_ctrl_t *p)
{
    if (!p || p->nozzlesCnt != 4 ||
        !p->nozzlesTemp)
        return nil;

    if (p->rightTemp != -200 ||
        p->leftTemp != -200)
        return nil;

    int changed = 0;

    auto scalarValid = [&](double value,
                           double limit) {

        if (!ff22Integer(value))
            return false;

        if (value == -200)
            return true;

        if (value == -100 ||
            (value > 0 && value <= limit)) {

            ++changed;
            return true;
        }

        return false;
    };

    if (!scalarValid(p->platformTemp, 120) ||
        !scalarValid(p->chamberTemp, 65))
        return nil;

    NSMutableArray *nozzles =
        [NSMutableArray arrayWithCapacity:4];

    for (int i=0; i<4; ++i) {

        double t = p->nozzlesTemp[i];

        if (!ff22Integer(t))
            return nil;

        if (t != -200) {

            if (t < 0 || t > 320)
                return nil;

            ++changed;
        }

        [nozzles addObject:@((int)t)];
    }

    if (changed != 1)
        return nil;

    return @{
        @"cmd": @"temperatureCtl_cmd",
        @"args": @{
            @"platform": @((int)p->platformTemp),
            @"rightNozzle": @(-200),
            @"leftNozzle": @(-200),
            @"chamber": @((int)p->chamberTemp),
            @"nozzles": nozzles
        }
    };
}

// Offline tests: no MQTT connection is opened.
// No physical commands are transmitted.

extern "C" int flashnetwork_v022_temperature_selftest()
{
    @autoreleasepool {

        int passed = 0;
        int failed = 0;

        auto check = [&](bool ok, const char *name) {

            fprintf(stderr,
                "[TEMP TEST] %s: %s\n",
                name,
                ok ? "PASSED" : "FAILED");

            if (ok) ++passed;
            else ++failed;
        };

        for (int heater=0; heater<6; ++heater) {

            double nozzles[4] = {
                -200,-200,-200,-200
            };

            fnet_temp_ctrl_t p{};

            p.platformTemp = -200;
            p.chamberTemp = -200;
            p.leftTemp = -200;
            p.rightTemp = -200;

            p.nozzlesTemp = nozzles;
            p.nozzlesCnt = 4;

            if (heater < 4)
                nozzles[heater] = 0;
            else if (heater == 4)
                p.platformTemp = -100;
            else
                p.chamberTemp = -100;

            NSDictionary *packet =
                ff22TemperaturePacket(&p);

            NSDictionary *args =
                packet[@"args"];

            NSArray *n = args[@"nozzles"];

            bool valid =
                packet != nil &&
                n.count == 4 &&
                [packet[@"cmd"]
                    isEqual:@"temperatureCtl_cmd"];

            valid = valid &&
                [args[@"platform"] intValue] ==
                    (heater == 4 ? -100 : -200);

            valid = valid &&
                [args[@"chamber"] intValue] ==
                    (heater == 5 ? -100 : -200);

            valid = valid &&
                [args[@"rightNozzle"] intValue] == -200 &&
                [args[@"leftNozzle"] intValue] == -200;

            for (int i=0; i<4; ++i)
                valid = valid &&
                    [n[i] intValue] ==
                        (heater == i ? 0 : -200);

            const char *names[] = {
                "T1 off; others unchanged",
                "T2 off; others unchanged",
                "T3 off; others unchanged",
                "T4 off; others unchanged",
                "Bed off; others unchanged",
                "Chamber off; others unchanged"
            };

            check(valid, names[heater]);
        }

        double nozzles[4] = {
            200,-200,-200,-200
        };

        fnet_temp_ctrl_t p{};

        p.platformTemp = -200;
        p.chamberTemp = -200;
        p.leftTemp = -200;
        p.rightTemp = -200;
        p.nozzlesTemp = nozzles;
        p.nozzlesCnt = 4;

        check(
            ff22TemperaturePacket(&p) != nil,
            "Valid single-heater target"
        );

        nozzles[0] = 321;

        check(
            ff22TemperaturePacket(&p) == nil,
            "Nozzle over-temperature blocked"
        );

        nozzles[0] = -200;
        p.platformTemp = 121;

        check(
            ff22TemperaturePacket(&p) == nil,
            "Bed over-temperature blocked"
        );

        p.platformTemp = -200;
        p.chamberTemp = 66;

        check(
            ff22TemperaturePacket(&p) == nil,
            "Chamber over-temperature blocked"
        );

        p.chamberTemp = -200;
        nozzles[0] = -100;

        check(
            ff22TemperaturePacket(&p) == nil,
            "Invalid nozzle sentinel blocked"
        );

        nozzles[0] = 200;
        nozzles[1] = 200;

        check(
            ff22TemperaturePacket(&p) == nil,
            "Multiple heater changes blocked"
        );

        nozzles[0] = -200;
        nozzles[1] = -200;

        check(
            ff22TemperaturePacket(&p) == nil,
            "Empty temperature command blocked"
        );

        p.nozzlesCnt = 5;

        check(
            ff22TemperaturePacket(&p) == nil,
            "Invalid nozzle count blocked"
        );

        fprintf(stderr,
            "[TEMP TEST] passed=%d failed=%d\n",
            passed, failed);

        return failed ? 1 : 0;
    }
}


extern "C" int fnet_connectionSend(
    void *conn,
    const fnet_conn_write_data_t *writeData)
{
    
    if (writeData &&
        writeData->type !=
            FNET_CONN_WRITE_UPDATE_DETAIL)
        fprintf(stderr,
            "[DISPATCH] type=%d; topic=%d; data=%d\n",
            int(writeData->type),
            writeData->topic != nullptr,
            writeData->data != nullptr);
    if (!conn || !writeData ||
        (!writeData->data &&
         writeData->type !=
            FNET_CONN_WRITE_UPDATE_DETAIL) ||
        !writeData->topic ||
        !*writeData->topic)
        return 4001;

    auto *c = static_cast<NativeConnection *>(conn);

    std::string materialJson;
    std::string startJobId;
    const char *json = nullptr;
    const char *action = nullptr;
    const char *category = nullptr;

    std::string startJobDevice;

    switch (writeData->type) {

    case FNET_CONN_WRITE_UPDATE_DETAIL:
    {
        json =
            "{\"cmd\":\"deviceUpdateDetail_cmd\","
            "\"args\":{}}";

        action = "refresh";
        category = "UPDATE DETAIL";

        break;
    }



    case FNET_CONN_WRITE_TEMP_CTRL:
    {
        @autoreleasepool {

            auto *p = static_cast<
                const fnet_temp_ctrl_t *>(
                    writeData->data);

            NSDictionary *packet =
                ff22TemperaturePacket(p);

            if (!packet) {

                fprintf(stderr,
                    "[TEMP] Invalid packet blocked\n");

                return -2203;
            }

            NSData *encoded =
                [NSJSONSerialization
                    dataWithJSONObject:packet
                    options:0 error:nullptr];

            if (!encoded)
                return FNET_ERROR;

            materialJson.assign(
                (const char *)encoded.bytes,
                encoded.length);

            fprintf(stderr,
                "[TEMP] Packet encoded successfully\n");
        }

        json = materialJson.c_str();
        action = "set";
        category = "TEMP";

        break;
    }



    case FNET_CONN_WRITE_CAMERA_STREAM_CTRL:
    {
        auto *ctrl =
            static_cast<const fnet_camera_stream_ctrl_t *>(
                writeData->data);

        action = ctrl->action;
        category = "CAMERA";

        if (!action) return 4001;

        if (strcmp(action, "open") == 0)
            json = "{\"cmd\":\"streamCtrl_cmd\",\"args\":{\"action\":\"open\"}}";
        else if (strcmp(action, "close") == 0)
            json = "{\"cmd\":\"streamCtrl_cmd\",\"args\":{\"action\":\"close\"}}";

        break;
    }

    case FNET_CONN_WRITE_LIGHT_CTRL:
    {
        auto *ctrl =
            static_cast<const fnet_light_ctrl_t *>(
                writeData->data);

        action = ctrl->lightStatus;
        category = "LIGHT";

        if (!action) return 4001;

        if (strcmp(action, "open") == 0)
            json = "{\"cmd\":\"lightControl_cmd\",\"args\":{\"status\":\"open\"}}";
        else if (strcmp(action, "close") == 0)
            json = "{\"cmd\":\"lightControl_cmd\",\"args\":{\"status\":\"close\"}}";

        break;
    }

    
case FNET_CONN_WRITE_MATL_STATION_CONFIG:
case FNET_CONN_WRITE_INDEP_MATL_CONFIG:
{
    bool station =
        writeData->type ==
        FNET_CONN_WRITE_MATL_STATION_CONFIG;

    const char *name = nullptr;
    const char *color = nullptr;
    int slot = -1;

    if (station) {
        auto *cfg =
            static_cast<const fnet_matl_station_config_t *>(
                writeData->data);

        name = cfg->materialName;
        color = cfg->materialColor;
        slot = cfg->slotId;

        if (slot < 0 || slot > 4)
            return FNET_INVALID_PARAMETER;
    } else {
        auto *cfg =
            static_cast<const fnet_indep_matl_config_t *>(
                writeData->data);

        name = cfg->materialName;
        color = cfg->materialColor;
    }

    if (!name || !*name || !color || !*color)
        return FNET_INVALID_PARAMETER;

    @autoreleasepool {
        NSString *mt =
            [NSString stringWithUTF8String:name];

        NSString *rgb =
            [NSString stringWithUTF8String:color];

        if (!mt || !rgb)
            return FNET_INVALID_PARAMETER;

        NSDictionary *args = station
            ? @{@"slot": @(slot),
                @"mt": mt,
                @"rgb": rgb}
            : @{@"mt": mt,
                @"rgb": rgb};

        NSDictionary *payload = @{
            @"cmd": station
                ? @"msConfig_cmd"
                : @"ipdMsConfig_cmd",
            @"args": args
        };

        NSData *encoded =
            [NSJSONSerialization
                dataWithJSONObject:payload
                options:0 error:nullptr];

        if (!encoded)
            return FNET_ERROR;

        materialJson.assign(
            (const char *)[encoded bytes],
            [encoded length]);
    }

    json = materialJson.c_str();
    action = "config";
    category = "MATERIAL";

    fprintf(stderr,
        "[MATERIAL] slot=%d name=%s color=%s\n",
        slot, name, color);

    break;
}


    case FNET_CONN_WRITE_JOB_CTRL:
    {
        auto *job =
            static_cast<const fnet_job_ctrl_t *>(
                writeData->data);

        if (!job->action ||
            !job->jobId || !*job->jobId) {
            fprintf(stderr,
                "[JOB CTRL] Missing action or jobID\n");
            return FNET_INVALID_PARAMETER;
        }

        action = job->action;

        if (strcmp(action, "cancel") &&
            strcmp(action, "pause") &&
            strcmp(action, "continue"))
            return FNET_INVALID_PARAMETER;

        @autoreleasepool {
            NSString *jid = job17String(job->jobId);
            NSString *act = job17String(action);

            if (!jid || !act)
                return FNET_INVALID_PARAMETER;

            if (!job17Encode(
                    @{@"cmd": @"jobCtl_cmd",
                      @"args": @{
                          @"jobID": jid,
                          @"action": act
                      }},
                    materialJson))
                return FNET_ERROR;
        }

        category = "JOB CTRL";
        json = materialJson.c_str();
        break;
    }

    case FNET_CONN_WRITE_START_CLOUND_JOB:
    {
        if (!job17Enabled()) {
            fprintf(stderr,
                "[SAFETY] MQTT print start blocked\n");
            return FNET_ERROR;
        }

        auto *job =
            static_cast<const fnet_clound_job_data_t *>(
                writeData->data);

        @autoreleasepool {
            if (!job17Validate(job) ||
                !job->jobIds ||
                !job->devSerialNumbers)
                return FNET_INVALID_PARAMETER;

            NSString *sn =
                job17String(job->devSerialNumbers[0]);

            NSString *jid =
                job17String(job->jobIds[0]);

            NSArray *mapping = job17Mapping(job);

            if (!sn.length || !jid.length || !mapping)
                return FNET_INVALID_PARAMETER;

            NSDictionary *args = @{
                @"filename": job17String(job->gcodeName),
                @"fileMd5": job17String(job->gcodeMd5),
                @"filepath": job17String(job->gcodeStorageUrl),
                @"thumbPath": job17String(job->thumbStorageUrl),
                @"printNow": @(job->printNow != 0),
                @"leveling": @(job->levelingBeforePrint != 0),
                @"flowCalibration": @(job->flowCalibration != 0),
                @"firstLayerInspection":
                    @(job->firstLayerInspection != 0),
                @"timeLapseVideo": @(job->timeLapseVideo != 0),
                @"useMs": @(job->useMatlStation != 0),
                @"tCount": @(job->gcodeToolCnt),
                @"ms": mapping
            };

            NSDictionary *packet = @{
                @"cmd": @"newJob_cmd",
                @"jobInfo": @[@[sn, jid]],
                @"args": args
            };

            if (!job17Encode(packet, materialJson))
                return FNET_ERROR;

            startJobId = job->jobIds[0];
            startJobDevice = job->devIds[0];
        }

        json = materialJson.c_str();
        category = "START JOB";
        action = "start";
        break;
    }

    default:
        fprintf(stderr,
            "[UNIMPLEMENTED TX] type=%d\n",
            int(writeData->type));
        return FNET_ERROR;
    }

    if (!json)
        return 4001;

    std::lock_guard<std::mutex> lock(c->ioMutex);

    if (c->stopping ||
        !c->online ||
        !c->client ||
        !MQTTClient_isConnected(c->client))
        return -1;



    if (writeData->type ==
            FNET_CONN_WRITE_TEMP_CTRL) {

        long long now =
            std::chrono::duration_cast<
                std::chrono::milliseconds>(
                std::chrono::steady_clock::now()
                    .time_since_epoch()
            ).count();

        long long readyAt =
            c->manualReadyAtMs.load();

        if (readyAt <= 0 ||
            now < readyAt ||
            now - readyAt > 25000) {

            fprintf(stderr,
                "[TEMP SAFETY] No fresh ready state\n");

            return -2201;
        }

        fprintf(stderr,
            "[TEMP SAFETY] Ready state confirmed\n");
    }


    if (!startJobId.empty()) {
        std::lock_guard<std::mutex> guard(job17Mutex);

        if (!job21.start(
                startJobDevice, startJobId)) {

            fprintf(stderr,
                "[SAFETY] Unknown or duplicate job blocked\n");

            return FNET_ERROR;
        }

        // Start reserved by lifecycle.
    }

    MQTTClient_message message =
        MQTTClient_message_initializer;

    message.payload = const_cast<char *>(json);
    message.payloadlen = (int)strlen(json);
    message.qos = 1;
    message.retained = 0;

    MQTTClient_deliveryToken token = 0;

    int rc = MQTTClient_publishMessage(
        c->client,
        writeData->topic,
        &message,
        &token);

    if (writeData->type !=
            FNET_CONN_WRITE_UPDATE_DETAIL ||
        rc != MQTTCLIENT_SUCCESS) {

        fprintf(stderr,
            "[%s TX] action=%s; result=%d\\n",
            category, action, rc);
    }

    
    if (writeData->type ==
            FNET_CONN_WRITE_TEMP_CTRL &&
        rc != MQTTCLIENT_SUCCESS)
        return -2202;

    return rc == MQTTCLIENT_SUCCESS ? 0 : -1;

}

extern "C" int fnet_getWanDevProductDetail(
    const char *clientId,
    const char *accessToken,
    const char *devId,
    fnet_dev_product_t **product,
    fnet_dev_detail_t **detail,
    int timeout)
{
    int rc = readWanDetailV013(
        clientId, accessToken, devId,
        product, detail, timeout);

    if (rc == 0 &&
        product && *product &&
        detail && *detail &&
        (*detail)->pid == 0x0029 &&
        (*detail)->lightStatus) {

        const char *state = (*detail)->lightStatus;

        if (strcmp(state, "open") == 0 ||
            strcmp(state, "close") == 0) {

            (*product)->lightCtrlState = 1;

            fprintf(stderr,
                "[CONTROL] Light enabled; state=%s\n",
                state);
        }
    }

    return rc;
}


extern "C" int fnet_connectionSendMulti(
    void *conn,
    const fnet_conn_write_multi_data_t *w,
    fnet_conn_write_multi_result_t **out)
{
    if (!out) return FNET_INVALID_PARAMETER;
    *out = nullptr;

    if (!conn || !w || !w->datas || !w->topics ||
        w->dataCnt < 1 || w->topicCnt < 1 ||
        w->topicCnt > 100 ||
        (w->dataCnt != 1 &&
         w->dataCnt != w->topicCnt))
        return FNET_INVALID_PARAMETER;

    fprintf(stderr,
        "[MULTI TX] type=%d topics=%d\n",
        int(w->type), w->topicCnt);

    if (w->type != FNET_CONN_WRITE_JOB_CTRL &&
        w->type != FNET_CONN_WRITE_START_CLOUND_JOB)
        return FNET_ERROR;

    if (w->type == FNET_CONN_WRITE_START_CLOUND_JOB &&
        w->topicCnt != 1)
        return FNET_INVALID_PARAMETER;

    auto *result =
        static_cast<fnet_conn_write_multi_result_t *>(
            calloc(1, sizeof(fnet_conn_write_multi_result_t)));

    if (!result) return FNET_ERROR;

    result->failedIndices = static_cast<int *>(
        calloc(w->topicCnt, sizeof(int)));

    if (!result->failedIndices) {
        free(result);
        return FNET_ERROR;
    }

    for (int i = 0; i < w->topicCnt; ++i) {
        fnet_conn_write_data_t single{};

        single.type = w->type;
        single.topic = w->topics[i];
        single.data = w->datas[
            w->dataCnt == 1 ? 0 : i
        ];
        single.qos = w->qos;

        int rc = fnet_connectionSend(conn, &single);

        if (rc != FNET_OK)
            result->failedIndices[
                result->failedCnt++
            ] = i;
    }

    *out = result;

    fprintf(stderr,
        "[MULTI TX] failed=%d\n",
        result->failedCnt);

    return FNET_OK;
}

extern "C" void fnet_freeWriteMultiResult(
    const fnet_conn_write_multi_result_t *r)
{
    if (!r) return;
    free(r->failedIndices);
    free(const_cast<fnet_conn_write_multi_result_t *>(r));
}
