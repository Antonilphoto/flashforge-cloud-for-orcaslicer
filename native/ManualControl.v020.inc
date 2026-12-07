#include <cmath>

static bool manual19Supported(
    fnet_conn_write_data_type_t type)
{
    switch (type) {
        case FNET_CONN_WRITE_TEMP_CTRL:
        case FNET_CONN_WRITE_PRINT_CTRL:
        case FNET_CONN_WRITE_AIR_FILTER_CTRL:
        case FNET_CONN_WRITE_CLEAR_FAN_CTRL:
        case FNET_CONN_WRITE_MOVE_CTRL:
        case FNET_CONN_WRITE_EXTRUDE_CTRL:
        case FNET_CONN_WRITE_HOMING_CTRL:
        case FNET_CONN_WRITE_MATL_STATION_CTRL:
        case FNET_CONN_WRITE_INDEP_MATL_CTRL:
        case FNET_CONN_WRITE_STATE_CTRL:
        case FNET_CONN_WRITE_ERROR_CODE_CTRL:
        case FNET_CONN_WRITE_PLATE_DETECT_CTRL:
        case FNET_CONN_WRITE_FIRST_LAYER_DETECT_CTRL:
            return true;
        default:
            return false;
    }
}

static NSString *manual19Text(const char *s)
{
    if (!s || !*s || strlen(s) > 1024)
        return nil;

    return [NSString stringWithUTF8String:s];
}

static bool manual19Switch(const char *s)
{
    return s && (
        strcmp(s, "open") == 0 ||
        strcmp(s, "close") == 0
    );
}

static bool manual19Decision(const char *s)
{
    return s && (
        strcmp(s, "continue") == 0 ||
        strcmp(s, "stop") == 0
    );
}


static bool manual20Number(double x)
{
    return std::isfinite(x) &&
        x >= -10000 && x <= 10000;
}

static NSNumber *manual20Integer(double x)
{
    return @((int)std::round(x));
}

static NSDictionary *manual19Encode(
    fnet_conn_write_data_type_t type,
    const void *data)
{
    if (!data &&
        type != FNET_CONN_WRITE_HOMING_CTRL)
        return nil;

    NSString *cmd = nil;

    NSMutableDictionary *args =
        [NSMutableDictionary dictionary];

    switch (type) {


        case FNET_CONN_WRITE_TEMP_CTRL:
        {
            auto *p = static_cast<
                const fnet_temp_ctrl_t *>(data);

            if (!manual20Number(p->platformTemp) ||
                !manual20Number(p->rightTemp) ||
                !manual20Number(p->leftTemp) ||
                !manual20Number(p->chamberTemp))
                return nil;

            if (p->nozzlesCnt != 0 &&
                p->nozzlesCnt != 4)
                return nil;

            if (p->nozzlesCnt &&
                !p->nozzlesTemp)
                return nil;

            NSMutableArray *nozzles =
                [NSMutableArray array];

            for (int i = 0;
                 i < p->nozzlesCnt; ++i) {

                double t = p->nozzlesTemp[i];

                if (!manual20Number(t))
                    return nil;

                [nozzles addObject:@(t)];
            }

            cmd = @"temperatureCtl_cmd";

            args[@"platform"] =
                manual20Integer(p->platformTemp);

            args[@"rightNozzle"] =
                manual20Integer(p->rightTemp);

            args[@"leftNozzle"] =
                manual20Integer(p->leftTemp);

            args[@"chamber"] =
                manual20Integer(p->chamberTemp);

            args[@"nozzles"] = nozzles;

            break;
        }

        case FNET_CONN_WRITE_PRINT_CTRL:
        {
            auto *p = static_cast<
                const fnet_print_ctrl_t *>(data);

            if (!manual20Number(
                    p->zAxisCompensation) ||
                !manual20Number(
                    p->printSpeedAdjust) ||
                !manual20Number(
                    p->coolingFanSpeed) ||
                !manual20Number(
                    p->coolingFanLeftSpeed) ||
                !manual20Number(
                    p->chamberFanSpeed))
                return nil;

            cmd = @"printerCtl_cmd";

            args[@"zAxisCompensation"] =
                @(p->zAxisCompensation);

            args[@"speed"] =
                manual20Integer(
                    p->printSpeedAdjust);

            args[@"coolingFan"] =
                manual20Integer(
                    p->coolingFanSpeed);

            args[@"coolingLeftFan"] =
                manual20Integer(
                    p->coolingFanLeftSpeed);

            args[@"chamberFan"] =
                manual20Integer(
                    p->chamberFanSpeed);

            break;
        }

        case FNET_CONN_WRITE_AIR_FILTER_CTRL:
        {
            auto *p = static_cast<
                const fnet_air_filter_ctrl_t *>(
                data);

            if (p->internalFanStatus &&
                *p->internalFanStatus) {

                if (!manual19Switch(
                    p->internalFanStatus))
                    return nil;

                args[@"internal"] =
                    manual19Text(
                        p->internalFanStatus);
            }

            if (p->externalFanStatus &&
                *p->externalFanStatus) {

                if (!manual19Switch(
                    p->externalFanStatus))
                    return nil;

                args[@"external"] =
                    manual19Text(
                        p->externalFanStatus);
            }

            if (!args[@"internal"] ||
                !args[@"external"])
                return nil;

            cmd = @"circulateCtl_cmd";
            break;
        }

        case FNET_CONN_WRITE_CLEAR_FAN_CTRL:
        {
            auto *p = static_cast<
                const fnet_clear_fan_ctrl_t *>(
                data);

            if (!manual19Switch(
                p->clearFanStatus))
                return nil;

            cmd = @"clearFan_cmd";

            args[@"status"] =
                manual19Text(
                    p->clearFanStatus);

            break;
        }

        case FNET_CONN_WRITE_MOVE_CTRL:
        {
            auto *p = static_cast<
                const fnet_move_ctrl_t *>(data);

            if (!p->axis ||
                (strcmp(p->axis, "x") &&
                 strcmp(p->axis, "y") &&
                 strcmp(p->axis, "z")) ||
                !std::isfinite(p->delta))
                return nil;

            cmd = @"moveCtrl_cmd";

            args[@"axis"] =
                manual19Text(p->axis);

            args[@"delta"] = @(p->delta);

            break;
        }

        case FNET_CONN_WRITE_EXTRUDE_CTRL:
        {
            auto *p = static_cast<
                const fnet_extrude_ctrl_t *>(
                data);

            if (!p->axis ||
                strcmp(p->axis, "e") ||
                !std::isfinite(p->delta))
                return nil;

            cmd = @"extrudeCtrl_cmd";

            args[@"axis"] = @"e";
            args[@"delta"] = @(p->delta);

            break;
        }

        case FNET_CONN_WRITE_HOMING_CTRL:
        {
            cmd = @"homingCtrl_cmd";
            break;
        }

        case FNET_CONN_WRITE_MATL_STATION_CTRL:
        {
            auto *p = static_cast<
                const fnet_matl_station_ctrl_t *>(
                data);

            if (p->slotId < 0 ||
                p->slotId > 4 ||
                (p->action != 0 &&
                 p->action != 1))
                return nil;

            cmd = @"ms_cmd";

            args[@"slot"] = @(p->slotId);
            args[@"action"] = @(p->action);

            break;
        }

        case FNET_CONN_WRITE_INDEP_MATL_CTRL:
        {
            auto *p = static_cast<
                const fnet_indep_matl_ctrl_t *>(
                data);

            if (p->action != 0 &&
                p->action != 1)
                return nil;

            cmd = @"ipdMs_cmd";
            args[@"action"] = @(p->action);

            break;
        }

        case FNET_CONN_WRITE_STATE_CTRL:
        {
            auto *p = static_cast<
                const fnet_state_ctrl_t *>(data);

            if (!p->action ||
                strcmp(
                    p->action,
                    "setClearPlatform"))
                return nil;

            cmd = @"stateCtrl_cmd";
            args[@"action"] =
                @"setClearPlatform";

            break;
        }

        case FNET_CONN_WRITE_ERROR_CODE_CTRL:
        {
            auto *p = static_cast<
                const fnet_error_code_ctrl_t *>(
                data);

            if (!p->action ||
                strcmp(
                    p->action,
                    "clearErrorCode"))
                return nil;

            NSString *error =
                manual19Text(p->errorCode);

            if (!error) return nil;

            cmd = @"errorCodeCtrl_cmd";

            args[@"action"] = @"clearErrorCode";
            args[@"errorCode"] = error;

            break;
        }

        case FNET_CONN_WRITE_PLATE_DETECT_CTRL:
        {
            auto *p = static_cast<
                const fnet_plate_detect_ctrl_t *>(
                data);

            if (!manual19Decision(p->action))
                return nil;

            cmd = @"plateDetectControl_cmd";

            args[@"action"] =
                manual19Text(p->action);

            break;
        }

        case FNET_CONN_WRITE_FIRST_LAYER_DETECT_CTRL:
        {
            auto *p = static_cast<
                const fnet_first_layer_detect_ctrl_t *>(
                data);

            if (!manual19Decision(p->action))
                return nil;

            cmd = @"firstLayerDetectControl_cmd";

            args[@"action"] =
                manual19Text(p->action);

            break;
        }

        default:
            return nil;
    }

    return @{
        @"cmd": cmd,
        @"args": args
    };
}

static int manual19Send(
    void *ptr,
    const fnet_conn_write_data_t *w)
{
    if (!ptr || !w ||
        !w->topic || !*w->topic)
        return FNET_INVALID_PARAMETER;

    @autoreleasepool {

        NSDictionary *obj =
            manual19Encode(w->type, w->data);

        if (!obj)
            return FNET_INVALID_PARAMETER;

        NSData *bytes =
            [NSJSONSerialization
                dataWithJSONObject:obj
                options:0 error:nullptr];

        if (!bytes) return FNET_ERROR;


        const char *allowedCmd =
            getenv("FLASHNETWORK_MANUAL_TEST_CMD");

        const char *allowedTopic =
            getenv("FLASHNETWORK_MANUAL_TEST_TOPIC");

        NSString *cmd = obj[@"cmd"];

        if (!allowedCmd ||
            !allowedTopic ||
            strcmp(allowedCmd, [cmd UTF8String]) ||
            strcmp(allowedTopic, w->topic)) {

            fprintf(stderr,
                "[MANUAL PREVIEW] type=%d; "
                "transmission blocked\n",
                int(w->type));

            return FNET_ERROR;
        }

        // Initial supervised tests only.
        // Numeric controls and safety decisions
        // remain preview-only.
        switch (w->type) {

            case FNET_CONN_WRITE_AIR_FILTER_CTRL:
            case FNET_CONN_WRITE_CLEAR_FAN_CTRL:
            case FNET_CONN_WRITE_HOMING_CTRL:
            case FNET_CONN_WRITE_MATL_STATION_CTRL:
            case FNET_CONN_WRITE_INDEP_MATL_CTRL:
                break;

            case FNET_CONN_WRITE_MOVE_CTRL:
            {
                auto *p = static_cast<
                    const fnet_move_ctrl_t *>(
                    w->data);

                if (std::fabs(p->delta) > 10)
                    return FNET_INVALID_PARAMETER;

                break;
            }

            case FNET_CONN_WRITE_EXTRUDE_CTRL:
            {
                auto *p = static_cast<
                    const fnet_extrude_ctrl_t *>(
                    w->data);

                if (std::fabs(p->delta) > 5)
                    return FNET_INVALID_PARAMETER;

                break;
            }

            default:
                return FNET_ERROR;
        }

        auto *c =
            static_cast<NativeConnection *>(ptr);

        std::lock_guard<std::mutex>
            lock(c->ioMutex);

        if (c->stopping ||
            !c->online ||
            !c->client ||
            !MQTTClient_isConnected(c->client))
            return FNET_ERROR;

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
            now - readyAt > 10000) {

            fprintf(stderr,
                "[SAFETY] Manual command blocked: "
                "no fresh ready state\n");

            return FNET_ERROR;
        }

        MQTTClient_message msg =
            MQTTClient_message_initializer;

        msg.payload =
            const_cast<void *>(bytes.bytes);

        msg.payloadlen = (int)bytes.length;
        msg.qos = 1;
        msg.retained = 0;

        MQTTClient_deliveryToken token = 0;

        int rc = MQTTClient_publishMessage(
            c->client, w->topic, &msg, &token);

        fprintf(stderr,
            "[MANUAL TX] cmd=%s result=%d\n",
            [cmd UTF8String], rc);

        return rc == MQTTCLIENT_SUCCESS ?
            FNET_OK : FNET_CONN_SEND_ERROR;

    }
}

static int manual19SendMulti(
    void *ptr,
    const fnet_conn_write_multi_data_t *w,
    fnet_conn_write_multi_result_t **out)
{
    if (!out)
        return FNET_INVALID_PARAMETER;

    *out = nullptr;

    if (!ptr || !w ||
        !w->topics ||
        w->topicCnt < 1 ||
        w->topicCnt > 100)
        return FNET_INVALID_PARAMETER;

    const bool home =
        w->type == FNET_CONN_WRITE_HOMING_CTRL;

    int dataCnt = home && w->dataCnt == 0 ?
        1 : w->dataCnt;

    if (dataCnt < 1 || dataCnt > 100)
        return FNET_INVALID_PARAMETER;

    if (!home && !w->datas)
        return FNET_INVALID_PARAMETER;

    if (dataCnt != 1 &&
        w->topicCnt != 1 &&
        dataCnt != w->topicCnt)
        return FNET_INVALID_PARAMETER;

    int count = dataCnt > w->topicCnt ?
        dataCnt : w->topicCnt;

    if (count != 1)
        return FNET_INVALID_PARAMETER;


    for (int i = 0; i < w->topicCnt; ++i) {
        if (!w->topics[i] || !*w->topics[i])
            return FNET_INVALID_PARAMETER;
    }

    auto *result = static_cast<
        fnet_conn_write_multi_result_t *>(
        calloc(1, sizeof(
            fnet_conn_write_multi_result_t)));

    if (!result) return FNET_ERROR;

    result->failedIndices = static_cast<int *>(
        calloc(count, sizeof(int)));

    if (!result->failedIndices) {
        free(result);
        return FNET_ERROR;
    }

    for (int i = 0; i < count; ++i) {

        fnet_conn_write_data_t single{};

        single.type = w->type;

        single.topic =
            w->topics[w->topicCnt == 1 ? 0 : i];

        single.data = home ? nullptr :
            w->datas[dataCnt == 1 ? 0 : i];

        single.qos = w->qos;

        int rc = manual19Send(ptr, &single);

        if (rc != FNET_OK) {
            result->failedIndices[
                result->failedCnt++
            ] = i;
        }
    }

    *out = result;

    return FNET_OK;
}

// Offline tests: no connection creation,
// no credentials, no MQTT transmission.
extern "C" int flashnetwork_v019_selftest()
{
    @autoreleasepool {

        int passed = 0;
        int failed = 0;

        auto check = [&](
            fnet_conn_write_data_type_t type,
            const void *data,
            NSString *cmd,
            NSDictionary *args)
        {
            NSDictionary *actual =
                manual19Encode(type, data);

            NSDictionary *expected = @{
                @"cmd": cmd,
                @"args": args
            };

            bool ok =
                [actual isEqual:expected];

            fprintf(stderr,
                "[SELFTEST] %s: %s\n",
                [cmd UTF8String],
                ok ? "PASSED" : "FAILED");

            if (ok) ++passed;
            else ++failed;
        };

        fnet_air_filter_ctrl_t air{
            "open", "close"
        };

        check(
            FNET_CONN_WRITE_AIR_FILTER_CTRL,
            &air, @"circulateCtl_cmd",
            @{@"internal": @"open",
              @"external": @"close"}
        );

        fnet_clear_fan_ctrl_t fan{"open"};

        check(
            FNET_CONN_WRITE_CLEAR_FAN_CTRL,
            &fan, @"clearFan_cmd",
            @{@"status": @"open"}
        );

        fnet_move_ctrl_t move{"x", 10};

        check(
            FNET_CONN_WRITE_MOVE_CTRL,
            &move, @"moveCtrl_cmd",
            @{@"axis": @"x", @"delta": @10}
        );

        fnet_extrude_ctrl_t extrude{"e", -5};

        check(
            FNET_CONN_WRITE_EXTRUDE_CTRL,
            &extrude, @"extrudeCtrl_cmd",
            @{@"axis": @"e", @"delta": @(-5)}
        );

        check(
            FNET_CONN_WRITE_HOMING_CTRL,
            nullptr, @"homingCtrl_cmd", @{}
        );

        fnet_matl_station_ctrl_t material{1, 0};

        check(
            FNET_CONN_WRITE_MATL_STATION_CTRL,
            &material, @"ms_cmd",
            @{@"slot": @1, @"action": @0}
        );

        fnet_indep_matl_ctrl_t independent{1};

        check(
            FNET_CONN_WRITE_INDEP_MATL_CTRL,
            &independent, @"ipdMs_cmd",
            @{@"action": @1}
        );

        fnet_state_ctrl_t state{
            "setClearPlatform"
        };

        check(
            FNET_CONN_WRITE_STATE_CTRL,
            &state, @"stateCtrl_cmd",
            @{@"action": @"setClearPlatform"}
        );

        fnet_error_code_ctrl_t error{
            "clearErrorCode", "TEST"
        };

        check(
            FNET_CONN_WRITE_ERROR_CODE_CTRL,
            &error, @"errorCodeCtrl_cmd",
            @{@"action": @"clearErrorCode",
              @"errorCode": @"TEST"}
        );

        fnet_plate_detect_ctrl_t plate{
            "continue"
        };

        check(
            FNET_CONN_WRITE_PLATE_DETECT_CTRL,
            &plate, @"plateDetectControl_cmd",
            @{@"action": @"continue"}
        );

        fnet_first_layer_detect_ctrl_t layer{
            "stop"
        };

        check(
            FNET_CONN_WRITE_FIRST_LAYER_DETECT_CTRL,
            &layer,
            @"firstLayerDetectControl_cmd",
            @{@"action": @"stop"}
        );

        fnet_move_ctrl_t invalid{"bad", 10};

        if (manual19Encode(
            FNET_CONN_WRITE_MOVE_CTRL,
            &invalid) == nil)
            ++passed;
        else
            ++failed;

        fprintf(stderr,
            "[SELFTEST] passed=%d failed=%d\n",
            passed, failed);

        return failed ? 1 : 0;
    }
}


extern "C" int flashnetwork_v020_selftest()
{
    @autoreleasepool {

        if (flashnetwork_v019_selftest())
            return 1;

        double nozzles[4] = {
            240, 235, 0, 0
        };

        fnet_temp_ctrl_t temp{};

        temp.platformTemp = 75.4;
        temp.rightTemp = -1;
        temp.leftTemp = -1;
        temp.chamberTemp = 45;
        temp.nozzlesTemp = nozzles;
        temp.nozzlesCnt = 4;

        NSDictionary *t = manual19Encode(
            FNET_CONN_WRITE_TEMP_CTRL,
            &temp);

        NSDictionary *expectedT = @{
            @"cmd": @"temperatureCtl_cmd",
            @"args": @{
                @"platform": @75,
                @"rightNozzle": @(-1),
                @"leftNozzle": @(-1),
                @"chamber": @45,
                @"nozzles": @[@240, @235, @0, @0]
            }
        };

        bool tempOK = [t isEqual:expectedT];

        fprintf(stderr,
            "[SELFTEST] temperatureCtl_cmd: %s\n",
            tempOK ? "PASSED" : "FAILED");

        fnet_print_ctrl_t print{};

        print.zAxisCompensation = 0.05;
        print.printSpeedAdjust = 100;
        print.coolingFanSpeed = 30;
        print.coolingFanLeftSpeed = 40;
        print.chamberFanSpeed = 50;

        NSDictionary *p = manual19Encode(
            FNET_CONN_WRITE_PRINT_CTRL,
            &print);

        NSDictionary *expectedP = @{
            @"cmd": @"printerCtl_cmd",
            @"args": @{
                @"zAxisCompensation": @0.05,
                @"speed": @100,
                @"coolingFan": @30,
                @"coolingLeftFan": @40,
                @"chamberFan": @50
            }
        };

        bool printOK = [p isEqual:expectedP];

        fprintf(stderr,
            "[SELFTEST] printerCtl_cmd: %s\n",
            printOK ? "PASSED" : "FAILED");

        temp.nozzlesCnt = 5;

        bool invalidOK =
            manual19Encode(
                FNET_CONN_WRITE_TEMP_CTRL,
                &temp) == nil;

        fprintf(stderr,
            "[SELFTEST] invalid nozzle count: %s\n",
            invalidOK ? "PASSED" : "FAILED");

        return tempOK && printOK && invalidOK ?
            0 : 1;
    }
}
