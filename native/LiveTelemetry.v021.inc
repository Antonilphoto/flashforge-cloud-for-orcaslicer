#include <cmath>
#include <cstdlib>
#include <cstring>

static NSDictionary *liveObject(id value)
{
    if ([value isKindOfClass:[NSDictionary class]])
        return (NSDictionary *)value;

    if ([value isKindOfClass:[NSString class]]) {
        NSData *bytes = [value dataUsingEncoding:NSUTF8StringEncoding];
        id obj = [NSJSONSerialization JSONObjectWithData:bytes
                                                 options:0 error:nil];
        if ([obj isKindOfClass:[NSDictionary class]])
            return (NSDictionary *)obj;
    }

    return nil;
}

static const char *liveText(id value)
{
    if ([value isKindOfClass:[NSString class]])
        return [value UTF8String];

    if ([value isKindOfClass:[NSNumber class]])
        return [[value stringValue] UTF8String];

    return "";
}

static char *liveDup(id value)
{
    const char *s = liveText(value);
    return fnet_allocString(s, (int)strlen(s));
}

static bool liveNumber(id value, double &out)
{
    if ([value isKindOfClass:[NSNumber class]]) {
        out = [value doubleValue];
        return std::isfinite(out);
    }

    const char *s = liveText(value);
    if (!s || !*s) return false;

    char *end = nullptr;
    double v = std::strtod(s, &end);

    if (end == s || *end || !std::isfinite(v))
        return false;

    out = v;
    return true;
}

static double liveNum(NSDictionary *obj, NSString *key)
{
    double v = 0;
    liveNumber(obj[key], v);
    return v;
}

static char *liveTopic(const char *topic, int len)
{
    if (!topic) return fnet_allocString("", 0);
    if (len <= 0) len = (int)strlen(topic);
    return fnet_allocString(topic, len);
}


#include <map>
#include <mutex>
#include <string>

static std::string eventLabel(id value)
{
    std::string v = liveText(value);

    if (v.empty() || v.size() > 64)
        return "unknown";

    for (char c : v) {
        if (!((c >= 'a' && c <= 'z') ||
              (c >= 'A' && c <= 'Z') ||
              c == '_'))
            return "redacted";
    }

    return v;
}

static void observeEvent(
    NSDictionary *root,
    NSDictionary *payload)
{
    static std::mutex mutex;
    static std::map<std::string, unsigned> counters;

    std::string event = eventLabel(root[@"eventType"]);
    std::string action = eventLabel(payload[@"action_type"]);
    std::string cmd = eventLabel(root[@"cmd"]);

    std::string key = event + "/" + action + "/" + cmd;

    std::lock_guard<std::mutex> lock(mutex);

    if (!counters.count(key) && counters.size() >= 128)
        return;

    unsigned n = ++counters[key];

    if (n == 1 || (n & (n - 1)) == 0) {
        fprintf(stderr,
            "[EVENT] type=%s action=%s cmd=%s count=%u\n",
            event.c_str(), action.c_str(), cmd.c_str(), n);
    }
}

static void observeCamera(NSDictionary *o)
{
    double camera = 0;
    bool available = liveNumber(o[@"camera"], camera);

    id stream = o[@"hlsStream"];

    NSUInteger len = 0;

    if ([stream isKindOfClass:[NSString class]])
        len = [stream length];

    std::string state =
        std::to_string(available) + "/" +
        std::to_string(camera) + "/" +
        std::to_string(len);

    static std::mutex mutex;
    static std::string previous;

    std::lock_guard<std::mutex> lock(mutex);

    if (state == previous)
        return;

    previous = state;

    fprintf(stderr,
        "[CAMERA] flag_present=%d flag=%.0f "
        "stream_length=%lu stream_object=%d\n",
        available, camera,
        (unsigned long)len,
        [stream isKindOfClass:[NSDictionary class]]);
}

static void handleLiveMessage(
    NativeConnection *c,
    const void *payload,
    int len,
    const char *topic,
    int topicLen)
{
    @autoreleasepool {
        if (!c || !payload || len <= 0 || len > 1048576)
            return;

        NSData *bytes = [NSData dataWithBytes:payload length:len];

        id parsed = [NSJSONSerialization JSONObjectWithData:bytes
                                                   options:0 error:nil];

        NSDictionary *root = liveObject(parsed);
        if (!root) return;

        NSString *event = root[@"eventType"];
        NSDictionary *p = liveObject(root[@"payload"]);
        observeEvent(root, p);

        if ([event isEqual:@"job_download"] ||
            [event isEqual:@"job_unzip"]) {

            if (!c->settings.readCallback || !p)
                return;

            if (!*liveText(p[@"jobId"]) ||
                !*liveText(p[@"deviceId"]))
                return;

            auto *j = static_cast<fnet_job_info_t *>(
                calloc(1, sizeof(fnet_job_info_t)));

            if (!j) return;

            j->jobId = liveDup(p[@"jobId"]);
            j->deviceId = liveDup(p[@"deviceId"]);
            j->status = liveDup(p[@"status"]);
            j->errorCode = liveDup(p[@"errorCode"]);
            j->percentage =
                (int)liveNum(p, @"percentage");

            fnet_conn_read_data_t rd{};

            rd.type = [event isEqual:@"job_download"]
                ? FNET_CONN_READ_JOB_DOWNLOAD
                : FNET_CONN_READ_JOB_UNZIP;

            rd.data = j;
            rd.topic = liveTopic(topic, topicLen);

            fprintf(stderr,
                "[JOB EVENT] %s percentage=%d\n",
                [event UTF8String],
                j->percentage);

            if (!j->jobId || !j->deviceId ||
                !j->status || !j->errorCode ||
                !rd.topic) {

                fnet_freeJobInfo(j);
                if (rd.topic) fnet_freeString(rd.topic);
                return;
            }

            c->settings.readCallback(
                &rd, c->settings.readCallbackData);

            return;
        }



        if ([event isEqual:@"kickoff"]) {
            fprintf(stderr,
                "[SESSION] Repeat login notification received\n");
            return;
        }


        if ([event isEqual:@"device_keep_alive"]) {

            NSDictionary *nested =
                liveObject(p[@"data"]);

            id candidates[] = {
                root[@"deviceID"],
                root[@"deviceId"],
                root[@"devId"],
                p[@"deviceID"],
                p[@"deviceId"],
                p[@"devId"],
                p[@"id"],
                nested[@"deviceID"],
                nested[@"deviceId"],
                nested[@"devId"],
                p[@"data"],
                root[@"payload"]
            };

            std::string device;

            for (id value : candidates) {

                const char *s = liveText(value);

                if (s && *s && strlen(s) <= 128 &&
                    cachedWanPid(s) == 0x0029) {

                    device = s;
                    break;
                }
            }

            static unsigned accepted = 0;
            static unsigned rejected = 0;

            if (device.empty()) {

                unsigned n = ++rejected;

                if (n == 1 || (n & (n - 1)) == 0) {

                    fprintf(stderr,
                        "[KEEP ALIVE] Unknown device format\n");

                    for (NSString *key in root)
                        fprintf(stderr,
                            "[KEEP SCHEMA] root.%s\n",
                            [key UTF8String]);

                    for (NSString *key in p)
                        fprintf(stderr,
                            "[KEEP SCHEMA] payload.%s\n",
                            [key UTF8String]);

                    for (NSString *key in nested)
                        fprintf(stderr,
                            "[KEEP SCHEMA] data.%s\n",
                            [key UTF8String]);
                }

                return;
            }

            if (!c->settings.readCallback)
                return;

            fnet_conn_read_data_t rd{};

            rd.type = FNET_CONN_READ_DEVICE_KEEP_ALIVE;

            rd.data = fnet_allocString(
                device.c_str(),
                (int)device.size());

            rd.topic = liveTopic(topic, topicLen);

            if (!rd.data || !rd.topic) {

                if (rd.data)
                    fnet_freeString(
                        static_cast<char *>(rd.data));

                if (rd.topic)
                    fnet_freeString(rd.topic);

                return;
            }

            unsigned n = ++accepted;

            if (n == 1 || (n & (n - 1)) == 0)
                fprintf(stderr,
                    "[KEEP ALIVE] Forwarded; count=%u\n",
                    n);

            c->settings.readCallback(
                &rd, c->settings.readCallbackData);

            return;
        }

        if (![event isEqual:@"device_action"])
            return;

        if (![p[@"action_type"] isEqual:@"device_status"])
            return;

        NSDictionary *o = liveObject(p[@"data"]);
        if (o) observeCamera(o);

        if (!o) {
            fprintf(stderr,
                "[LIVE] Device status has no data object\n");
            return;
        }

        const char *deviceId = liveText(o[@"deviceID"]);

        if (!deviceId || !*deviceId)
            return;

        const int pid = cachedWanPid(deviceId);

        if (pid != 0x0029)
            return;

        c->manualReadyAtMs = 0;

        NSArray *temps = o[@"nozzleTemps"];
        NSArray *targets = o[@"nozzleTargetTemps"];

        NSDictionary *ms = liveObject(o[@"matlStationInfo"]);
        NSArray *slots = ms[@"slotInfos"];

        double bed = 0;
        double chamber = 0;
        double progress = 0;

        bool chamberOK =
            liveNumber(o[@"chamberTemp"], chamber) ||
            liveNumber(o[@"chamberTemperature"], chamber);

        if (![temps isKindOfClass:[NSArray class]] ||
            ![targets isKindOfClass:[NSArray class]] ||
            temps.count != 4 ||
            targets.count != 4 ||
            ![slots isKindOfClass:[NSArray class]] ||
            slots.count != 4 ||
            !liveNumber(o[@"platformCurTemperature"], bed) ||
            !liveNumber(o[@"progress"], progress) ||
            progress < 0 || progress > 1 ||
            !chamberOK ||
            !*liveText(o[@"status"])) {

            fprintf(stderr,
                "[LIVE] Incomplete snapshot; ignored\n");
            return;
        }

        double current[4];
        double target[4];

        for (int i = 0; i < 4; ++i) {
            if (!liveNumber(temps[i], current[i]) ||
                !liveNumber(targets[i], target[i]))
                return;
        }

        if (!c->settings.readCallback)
            return;

        auto *d = (fnet_dev_detail_t *)
            calloc(1, sizeof(fnet_dev_detail_t));

        if (!d) return;

        d->pid = pid;
        d->nozzleCnt = 4;
        d->nozzleStyle = (int)liveNum(o, @"nozzleStyle");

        d->nozzleTemps = (double *)calloc(4, sizeof(double));
        d->nozzleTargetTemps = (double *)calloc(4, sizeof(double));

        if (!d->nozzleTemps || !d->nozzleTargetTemps) {
            fnet_freeDevDetail(d);
            return;
        }

        memcpy(d->nozzleTemps, current, sizeof(current));
        memcpy(d->nozzleTargetTemps, target, sizeof(target));

#define LS(field, key) d->field = liveDup(o[@key])
#define LN(field, key) d->field = liveNum(o, @key)

        LS(devId, "deviceID");
        LS(measure, "measure");
        LS(nozzleModel, "nozzleModel");
        LS(firmwareVersion, "firmwareVersion");
        LS(macAddr, "mac");
        LS(ipAddr, "ipAddress");
        LS(name, "printerName");
        LS(location, "location");
        LS(status, "status");
        if (d->status &&
            strcmp(d->status, "ready") == 0) {

            c->manualReadyAtMs =
                std::chrono::duration_cast<
                    std::chrono::milliseconds>(
                    std::chrono::steady_clock::now()
                        .time_since_epoch()
                ).count();
        }

        LS(jobId, "jobID");

        job21Observe(
            d->devId,
            d->jobId,
            d->status
        );

        LS(printFileName, "fileName");
        LS(printFileThumbUrl, "thumbnailPath");

        LN(printLayer, "printLayer");
        LN(targetPrintLayer, "targetLayer");

        d->printProgress = progress;
        d->platTemp = bed;
        d->chamberTemp = chamber;

        LN(platTargetTemp, "platformTargetTemperature");

        double chamberTarget = 0;
        if (!liveNumber(o[@"chamberTargetTemp"], chamberTarget))
            liveNumber(o[@"chamberTargetTemperature"], chamberTarget);

        d->chamberTargetTemp = chamberTarget;

        LN(rightTemp, "rightTemperature");
        LN(rightTargetTemp, "rightTargetTemperature");
        LN(leftTemp, "leftTemperature");
        LN(leftTargetTemp, "leftTargetTemperature");

        LN(fillAmount, "fillingAmount");
        LN(zAxisCompensation, "zAxisCompensation");

        LS(rightFilamentType, "rightFilamentType");
        LS(leftFilamentType, "leftFilamentType");

        LN(currentPrintSpeed, "currentSpeed");
        LN(printSpeedAdjust, "entiretySpeed");
        LN(printDuration, "duration");
        LN(estimatedTime, "estimateTime");
        LN(estimatedRightLen, "estimateLengthRight");
        LN(estimatedLeftLen, "estimateLengthLeft");
        LN(estimatedRightWeight, "modelWeight");

        LN(coolingFanSpeed, "coolingFan");
        LN(coolingFanLeftSpeed, "coolingLeftFan");
        LN(chamberFanSpeed, "chamberFan");

        LN(hasRightFilament, "hasRightFilament");
        LN(hasLeftFilament, "hasLeftFilement");
        LN(hasMatlStation, "hasMs");

        LS(internalFanStatus, "internal");
        LS(externalFanStatus, "external");
        LS(clearFanStatus, "clearFan");
        LS(doorStatus, "door");
        LS(lightStatus, "light");
        LS(autoShutdown, "delayClose");

        LN(autoShutdownTime, "delayTime");
        LN(tvoc, "tvoc");
        LN(remainingDiskSpace, "remainMemory");
        LN(cumulativePrintTime, "cumulativePrintTime");
        LN(cumulativeFilament, "cumulativeFilament");

        d->hasCumulativePrintTimeSecond =
            liveNumber(o[@"cumulativePrintTimeSecond"],
                       d->cumulativePrintTimeSecond);

        LS(errorCode, "errorCode");

        
        NSString *stream = nil;
        id rawStream = o[@"hlsStream"];

        if ([rawStream isKindOfClass:[NSString class]]) {
            NSURL *url = [NSURL URLWithString:rawStream];
            NSString *scheme = [[url scheme] lowercaseString];

            if (([scheme isEqualToString:@"https"] ||
                 [scheme isEqualToString:@"http"]) &&
                [[url host] length] > 0) {

                stream = (NSString *)rawStream;
            }
        }

        d->cameraStreamUrl = liveDup(stream ?: @"");

        static int previousStreamState = -1;
        int streamState = stream != nil;

        if (previousStreamState != streamState) {
            previousStreamState = streamState;

            fprintf(stderr,
                "[VIDEO] URL accepted=%d; length=%lu\\n",
                streamState,
                (unsigned long)[stream length]);
        }

        d->polarRegisterCode = liveDup(@"");
        d->flashRegisterCode = liveDup(@"");

        LN(lidar, "lidar");

        // Read-only version: do not enable controls yet.
        
        d->camera =
            (liveNum(o, @"camera") == 1 && stream != nil)
            ? 1 : 2;

        d->moveCtrl = 2;
        d->extrudeCtrl = 2;

#undef LS
#undef LN

        auto &m = d->matlStationInfo;

        m.slotInfos = (fnet_matl_slot_info_t *)
            calloc(4, sizeof(fnet_matl_slot_info_t));

        if (!m.slotInfos) {
            fnet_freeDevDetail(d);
            return;
        }

        m.slotCnt = 4;
        m.currentSlot = (int)liveNum(ms, @"currentSlot");
        m.currentLoadSlot = (int)liveNum(ms, @"currentLoadSlot");
        m.stateAction = (int)liveNum(ms, @"stateAction");
        m.stateStep = (int)liveNum(ms, @"stateStep");

        for (int i = 0; i < 4; ++i) {
            NSDictionary *slot = liveObject(slots[i]);

            if (!slot) {
                fnet_freeDevDetail(d);
                return;
            }

            m.slotInfos[i].slotId = (int)liveNum(slot, @"slotId");
            m.slotInfos[i].hasFilament =
                (int)liveNum(slot, @"hasFilament");

            m.slotInfos[i].materialName =
                liveDup(slot[@"materialName"]);

            m.slotInfos[i].materialColor =
                liveDup(slot[@"materialColor"]);
        }

        NSDictionary *indep = liveObject(o[@"indepMatlInfo"]);

        d->indepMatlInfo.stateAction =
            (int)liveNum(indep, @"stateAction");

        d->indepMatlInfo.stateStep =
            (int)liveNum(indep, @"stateStep");

        d->indepMatlInfo.materialName =
            liveDup(indep[@"materialName"]);

        d->indepMatlInfo.materialColor =
            liveDup(indep[@"materialColor"]);

        fnet_conn_read_data_t rd{};
        rd.type = FNET_CONN_READ_DEVICE_DETAIL;
        rd.data = d;
        rd.topic = liveTopic(topic, topicLen);

        fprintf(stderr,
            "[LIVE] T1 %.1f T2 %.1f T3 %.1f T4 %.1f "
            "Bed %.1f Chamber %.1f Progress %.1f%% "
            "Layer %d/%d\n",
            current[0], current[1], current[2], current[3],
            bed, chamber, progress * 100,
            d->printLayer, d->targetPrintLayer);

        // Ownership passes to the Flash Studio event queue.
        c->settings.readCallback(
            &rd, c->settings.readCallbackData);
    }
}
