
static std::mutex job17Mutex;

struct Job21Cycle {

    std::string device;
    std::string jobId;
    std::string observedDevice;

    bool attempted = false;
    bool started = false;
    bool terminal = false;

    long long readyAt = 0;

    void invalidate()
    {
        readyAt = 0;
    }

    void observe(
        const std::string &dev,
        const std::string &id,
        const std::string &status,
        long long now)
    {
        if (dev.empty())
            return;

        if (attempted && dev != device)
            return;

        observedDevice = dev;
        readyAt = 0;

        if (attempted &&
            !jobId.empty() &&
            id == jobId &&
            (status == "completed" ||
             status == "cancel")) {

            terminal = true;
        }

        if (status != "ready")
            return;

        if (!attempted ||
            (terminal &&
             (id.empty() || id == jobId))) {

            readyAt = now;
        }
    }

    bool reserve(
        const std::string &dev,
        long long now)
    {
        if (dev.empty() ||
            observedDevice != dev ||
            readyAt <= 0 ||
            now < readyAt ||
            now - readyAt > 10000)
            return false;

        if (attempted &&
            (!terminal || device != dev))
            return false;

        device = dev;
        jobId.clear();

        attempted = true;
        started = false;
        terminal = false;
        readyAt = 0;

        return true;
    }

    void created(const std::string &id)
    {
        if (attempted &&
            jobId.empty() &&
            !id.empty()) {

            jobId = id;
        }
    }

    bool start(
        const std::string &dev,
        const std::string &id)
    {
        if (!attempted ||
            started ||
            terminal ||
            dev != device ||
            id.empty() ||
            id != jobId)
            return false;

        started = true;
        return true;
    }
};

static Job21Cycle job21;

static long long job21Now()
{
    return std::chrono::duration_cast<
        std::chrono::milliseconds>(
        std::chrono::steady_clock::now()
            .time_since_epoch()
    ).count();
}

static void job21Observe(
    const char *device,
    const char *id,
    const char *status)
{
    if (!device || !status)
        return;

    std::lock_guard<std::mutex>
        guard(job17Mutex);

    bool before = job21.terminal;

    job21.observe(
        device,
        id ? id : "",
        status,
        job21Now()
    );

    if (!before && job21.terminal) {
        fprintf(stderr,
            "[JOB CYCLE] Terminal state confirmed\n");
    }

    if (job21.readyAt &&
        job21.terminal) {

        fprintf(stderr,
            "[JOB CYCLE] Next job permitted\n");
    }
}

static void job21Invalidate()
{
    std::lock_guard<std::mutex>
        guard(job17Mutex);

    job21.invalidate();
}

extern "C" int flashnetwork_v021_selftest()
{
    int passed = 0;
    int failed = 0;

    auto check = [&](bool ok, const char *name) {
        fprintf(stderr,
            "[CYCLE TEST] %s: %s\n",
            name, ok ? "PASSED" : "FAILED");

        if (ok) ++passed;
        else ++failed;
    };

    Job21Cycle a;

    const long long t = 100000;

    check(!a.reserve("A", t),
        "No state: blocked");

    a.observe("A", "", "printing", t);

    check(!a.reserve("A", t),
        "Printing: blocked");

    a.observe("A", "", "ready", t);

    check(!a.reserve("B", t),
        "Wrong device: blocked");

    check(a.reserve("A", t),
        "First job: permitted");

    check(!a.reserve("A", t),
        "Duplicate creation: blocked");

    a.created("job1");

    check(!a.start("A", "wrong"),
        "Wrong job ID: blocked");

    check(!a.start("B", "job1"),
        "Wrong start device: blocked");

    check(a.start("A", "job1"),
        "First start: permitted");

    check(!a.start("A", "job1"),
        "Duplicate start: blocked");

    a.observe("B", "job1", "completed", t+1);
    a.observe("A", "", "ready", t+2);

    check(!a.reserve("A", t+2),
        "Foreign completion: blocked");

    a.observe("A", "wrong", "completed", t+3);
    a.observe("A", "", "ready", t+4);

    check(!a.reserve("A", t+4),
        "Unrelated job completion: blocked");

    a.observe("A", "job1", "completed", t+5);

    check(!a.reserve("A", t+5),
        "Completed but not ready: blocked");

    a.observe("A", "job1", "ready", t+6);

    check(a.reserve("A", t+6),
        "Second job: permitted");

    a.created("job2");

    check(a.start("A", "job2"),
        "Second start: permitted");

    a.observe("A", "job2", "cancel", t+7);
    a.observe("A", "", "ready", t+8);

    check(a.reserve("A", t+8),
        "Next job after cancellation: permitted");

    Job21Cycle uncertain;

    uncertain.observe("A", "", "ready", t);

    check(uncertain.reserve("A", t),
        "Uncertain request reserved");

    uncertain.observe(
        "A", "", "ready", t+1
    );

    check(!uncertain.reserve("A", t+1),
        "Lost response: no automatic retry");

    Job21Cycle stale;

    stale.observe("A", "", "ready", t);

    check(!stale.reserve("A", t+10001),
        "Stale ready state: blocked");

    stale.observe("A", "", "ready", t);

    stale.invalidate();

    check(!stale.reserve("A", t),
        "Disconnected: blocked");

    fprintf(stderr,
        "[CYCLE TEST] passed=%d failed=%d\n",
        passed, failed);

    return failed ? 1 : 0;
}

static bool job17Enabled()
{
    const char *v = getenv("FLASHNETWORK_PRINT_ENABLE");
    return v && strcmp(v, "1") == 0;
}

static NSString *job17String(const char *s)
{
    return s
        ? [NSString stringWithUTF8String:s]
        : nil;
}



static void ff514ArchivePacket(
    NSDictionary *value)
{
    const char *path = getenv("FF514_HISTORY_DIR");

    if (!path || !*path || !value)
        return;

    @try {

        NSMutableDictionary *safe =
            [NSMutableDictionary dictionary];

        NSString *filename = nil;

        if (value[@"fileMeta"] &&
            value[@"deviceID"]) {

            filename = @"cloud_create_job.json";

            NSArray *keys = @[
                @"printNow",
                @"levelingBeforePrint",
                @"flowCalibration",
                @"firstLayerInspection",
                @"timeLapseVideo",
                @"useMs",
                @"tCount",
                @"ms",
                @"plateNo"
            ];

            for (NSString *key in keys)
                if (value[key])
                    safe[key] = value[key];

            safe[@"deviceCount"] =
                @([value[@"deviceID"] count]);

            for (NSString *key in
                    @[@"fileMeta", @"thumbMeta"]) {

                NSDictionary *meta = value[key];

                NSMutableDictionary *clean =
                    [NSMutableDictionary dictionary];

                for (NSString *field in
                        @[@"name", @"contentType",
                          @"md5", @"size"]) {

                    if (meta[field])
                        clean[field] = meta[field];
                }

                safe[key] = clean;
            }

        } else if (
            [value[@"cmd"]
                isEqualToString:@"newJob_cmd"]) {

            filename = @"mqtt_start_job.json";

            safe[@"cmd"] = value[@"cmd"];

            NSDictionary *args = value[@"args"];

            NSMutableDictionary *clean =
                [NSMutableDictionary dictionary];

            NSArray *keys = @[
                @"filename",
                @"fileMd5",
                @"printNow",
                @"leveling",
                @"flowCalibration",
                @"firstLayerInspection",
                @"timeLapseVideo",
                @"useMs",
                @"tCount",
                @"ms"
            ];

            for (NSString *key in keys)
                if (args[key])
                    clean[key] = args[key];

            safe[@"args"] = clean;

            safe[@"jobCount"] =
                @([value[@"jobInfo"] count]);
        }

        if (!filename)
            return;

        safe[@"captureStage"] =
            @"serialized_before_transport";

        NSData *bytes =
            [NSJSONSerialization
                dataWithJSONObject:safe
                options:NSJSONWritingPrettyPrinted
                error:nil];

        if (!bytes)
            return;

        NSString *directory =
            [NSString stringWithUTF8String:path];

        if (!directory)
            return;

        NSString *target =
            [directory
                stringByAppendingPathComponent:filename];

        [bytes writeToFile:target atomically:YES];

    } @catch (NSException *exception) {

        fprintf(stderr,
            "[HISTORY] Native archive failed\n");
    }
}


static bool job17Encode(
    NSDictionary *value,
    std::string &out)
{
    NSData *encoded =
        [NSJSONSerialization
            dataWithJSONObject:value
            options:0 error:nullptr];

    if (!encoded) return false;

    out.assign(
        (const char *)[encoded bytes],
        [encoded length]);

    ff514ArchivePacket(value);

    return true;
}

static bool job17Validate(
    const fnet_clound_job_data_t *j)
{
    if (!j || j->devCnt != 1 ||
        !j->devIds || !j->devIds[0] ||
        cachedWanPid(j->devIds[0]) != 0x0029 ||
        j->gcodeSize <= 0 ||
        j->thumbSize <= 0 ||
        j->gcodeToolCnt < 1 ||
        j->gcodeToolCnt > 4 ||
        !j->materialMappings)
        return false;

    const char *strings[] = {
        j->gcodeName, j->gcodeType, j->gcodeMd5,
        j->thumbName, j->thumbType, j->thumbMd5,
        j->bucketName, j->endpoint,
        j->gcodeStorageKey, j->gcodeStorageUrl,
        j->thumbStorageKey, j->thumbStorageUrl
    };

    for (const char *s : strings)
        if (!s || !*s || !job17String(s))
            return false;

    return true;
}

static NSArray *job17Mapping(
    const fnet_clound_job_data_t *j)
{
    NSMutableArray *result =
        [NSMutableArray array];

    for (int i = 0; i < j->gcodeToolCnt; ++i) {

        const auto &m = j->materialMappings[i];

        NSString *mt =
            job17String(m.materialName);

        NSString *srgb =
            job17String(m.toolMaterialColor);

        NSString *trgb =
            job17String(m.slotMaterialColor);

        if (!mt || !srgb || !trgb)
            return nil;

        [result addObject:@{
            @"tNum": @(m.toolId),
            @"slot": @(m.slotId),
            @"mt": mt,
            @"sRgb": srgb,
            @"tRgb": trgb
        }];
    }

    return result;
}
