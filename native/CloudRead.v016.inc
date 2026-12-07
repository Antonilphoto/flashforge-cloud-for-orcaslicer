static NSDictionary *read15Dict(id value)
{
    return [value isKindOfClass:[NSDictionary class]]
        ? (NSDictionary *)value : nil;
}

static NSArray *read15Array(id value)
{
    return [value isKindOfClass:[NSArray class]]
        ? (NSArray *)value : nil;
}

static NSString *read15String(id value)
{
    return [value isKindOfClass:[NSString class]]
        ? (NSString *)value : nil;
}

static NSNumber *read15Number(id value)
{
    return [value isKindOfClass:[NSNumber class]]
        ? (NSNumber *)value : nil;
}

static char *read15Dup(id value)
{
    NSString *s = read15String(value);

    const char *p = s ? [s UTF8String] : "";

    return p ? strdup(p) : nullptr;
}

static int read15Cloud(
    const char *clientId,
    const char *accessToken,
    const char *devId,
    int timeout,
    bool video,
    int maxCount,
    NSDictionary **out)
{
    *out = nil;

    if (!clientId || !*clientId ||
        !accessToken || !*accessToken ||
        !devId || !*devId ||
        strpbrk(clientId, "\r\n") ||
        strpbrk(accessToken, "\r\n"))
        return FNET_INVALID_PARAMETER;

    NSString *device =
        [NSString stringWithUTF8String:devId];

    NSCharacterSet *allowed = [
        NSCharacterSet
        characterSetWithCharactersInString:
        @"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~"
    ];

    NSString *escaped = [
        device
        stringByAddingPercentEncodingWithAllowedCharacters:
        allowed
    ];

    if (!escaped)
        return FNET_INVALID_PARAMETER;

    std::string url =
        "https://api.voxelshare.com"
        "/api/v2/external/truck/device/";

    url += video
        ? "delay_video/list?id="
        : "local_files?id=";

    url += [escaped UTF8String];

    if (video) {
        url += "&currentPage=1&pageSize=";
        url += std::to_string(
            maxCount > 0 ? maxCount : 20);
    }

    const char *tag =
        video ? "TIMELAPSE" : "LOCAL FILES";

    std::string body;
    long status = 0;

    CURLcode rc = requestProfile(
        accessToken,
        timeout > 0 ? timeout : 15000,
        body, status, nullptr,
        url.c_str(), clientId);

    fprintf(stderr,
        "[%s] HTTP %ld; curl %d; bytes %zu\n",
        tag, status, int(rc), body.size());

    if (rc != CURLE_OK)
        return FNET_ERROR;

    if (status == 401)
        return FNET_UNAUTHORIZED;

    if (status != 200)
        return FNET_ERROR;

    NSDictionary *root = read15Dict(
        [NSJSONSerialization JSONObjectWithData:
            [NSData dataWithBytes:body.data()
                          length:body.size()]
            options:0 error:nullptr]);

    NSNumber *code = read15Number(root[@"code"]);

    if (!root || !code || [code intValue] != 0)
        return FNET_ERROR;

    *out = root;

    return FNET_OK;
}

extern "C" void fnet_freeTimeLapseVideoList(
    fnet_time_lapse_video_data_t *items,
    int count)
{
    if (!items) return;

    for (int i = 0; i < count; ++i) {
        free(items[i].jobId);
        free(items[i].fileName);
        free(items[i].videoUrl);
        free(items[i].thumbUrl);
    }

    free(items);
}

extern "C" int fnet_getWanDevTimeLapseVideoList(
    const char *clientId,
    const char *accessToken,
    const char *devId,
    int maxVideoCnt,
    fnet_time_lapse_video_data_t **videoDatas,
    int *videoCnt,
    int msTimeout)
{
    if (!videoDatas || !videoCnt)
        return FNET_INVALID_PARAMETER;

    *videoDatas = nullptr;
    *videoCnt = 0;

    @autoreleasepool {
        NSDictionary *root = nil;

        int rc = read15Cloud(
            clientId, accessToken, devId,
            msTimeout, true, maxVideoCnt, &root);

        if (rc != FNET_OK)
            return rc;

        NSDictionary *data =
            read15Dict(root[@"data"]);

        NSArray *videos =
            read15Array(data[@"videos"]);

        if (!videos || [videos count] > 10000)
            return FNET_ERROR;

        int count = (int)[videos count];

        if (!count) {
            fprintf(stderr, "[TIMELAPSE] 0 videos\n");
            return FNET_OK;
        }

        auto *items =
            static_cast<fnet_time_lapse_video_data_t *>(
                calloc(count, sizeof(
                    fnet_time_lapse_video_data_t)));

        if (!items) return FNET_ERROR;

        for (int i = 0; i < count; ++i) {
            NSDictionary *v =
                read15Dict(videos[i]);

            if (!v ||
                !read15String(v[@"jobID"]) ||
                !read15String(v[@"filename"]) ||
                !read15String(v[@"videoUrl"])) {

                fnet_freeTimeLapseVideoList(items, count);
                return FNET_ERROR;
            }

            items[i].jobId =
                read15Dup(v[@"jobID"]);

            items[i].fileName =
                read15Dup(v[@"filename"]);

            items[i].videoUrl =
                read15Dup(v[@"videoUrl"]);

            items[i].thumbUrl =
                read15Dup(v[@"thumbnail"]);

            if (!items[i].jobId ||
                !items[i].fileName ||
                !items[i].videoUrl ||
                !items[i].thumbUrl) {

                fnet_freeTimeLapseVideoList(items, count);
                return FNET_ERROR;
            }

            NSString *resolution =
                read15String(v[@"resolution"]);


            if (resolution) {

                resolution = [
                    resolution
                    stringByReplacingOccurrencesOfString:@"X"
                    withString:@"x"
                ];

                resolution = [
                    resolution
                    stringByReplacingOccurrencesOfString:@"×"
                    withString:@"x"
                ];

                fprintf(stderr,
                    "[TIMELAPSE RESOLUTION] %.80s\n",
                    [resolution UTF8String]);
            }

            int w = 0, h = 0;

            if (resolution &&
                sscanf([resolution UTF8String],
                    "%dx%d", &w, &h) == 2 &&
                w > 0 && h > 0 &&
                w <= 16384 && h <= 16384) {

                items[i].width = w;
                items[i].height = h;
            }

            fprintf(stderr,
                "[TIMELAPSE] item=%d resolution=%dx%d\n",
                i, items[i].width, items[i].height);
        }

        *videoDatas = items;
        *videoCnt = count;

        fprintf(stderr,
            "[TIMELAPSE] PASSED; count=%d\n", count);

        return FNET_OK;
    }
}

extern "C" void fnet_freeGcodeList(
    fnet_gcode_data_t *items,
    int count)
{
    if (!items) return;

    for (int i = 0; i < count; ++i) {
        free(items[i].fileName);
        free(items[i].thumbUrl);

        if (items[i].gcodeToolDatas) {
            for (int j = 0;
                 j < items[i].gcodeToolCnt; ++j) {

                free(items[i].gcodeToolDatas[j].materialName);
                free(items[i].gcodeToolDatas[j].materialColor);
            }

            free(items[i].gcodeToolDatas);
        }
    }

    free(items);
}

extern "C" int fnet_getWanDevGcodeList(
    const char *clientId,
    const char *accessToken,
    const char *devId,
    fnet_gcode_data_t **gcodeDatas,
    int *gcodeCnt,
    int msTimeout)
{
    if (!gcodeDatas || !gcodeCnt)
        return FNET_INVALID_PARAMETER;

    *gcodeDatas = nullptr;
    *gcodeCnt = 0;

    @autoreleasepool {
        NSDictionary *root = nil;

        int rc = read15Cloud(
            clientId, accessToken, devId,
            msTimeout, false, 0, &root);

        if (rc != FNET_OK)
            return rc;

        NSArray *files = read15Array(root[@"data"]);

        if (!files || [files count] > 10000)
            return FNET_ERROR;

        int count = (int)[files count];

        if (!count) return FNET_OK;

        auto *items = static_cast<fnet_gcode_data_t *>(
            calloc(count, sizeof(fnet_gcode_data_t)));

        if (!items) return FNET_ERROR;

        for (int i = 0; i < count; ++i) {

            NSDictionary *f = read15Dict(files[i]);

            NSDictionary *d =
                read15Dict(f[@"file_detail"]);

            NSString *name =
                read15String(f[@"file_name"]);

            if (!name)
                name = read15String(d[@"name"]);

            if (!name || !d) {
                fnet_freeGcodeList(items, count);
                return FNET_ERROR;
            }

            auto &item = items[i];

            item.fileName = read15Dup(name);

            // Thumbnail mapping is not yet verified.
            
            NSDictionary *fileObject =
                read15Dict(f[@"file_obj"]);

            NSString *thumb =
                read15String(fileObject[@"url"]);

            item.thumbUrl = read15Dup(thumb ?: @"");

            fprintf(stderr,
                "[LOCAL THUMB] item=%d available=%d\n",
                i, thumb && [thumb length] > 0);


            item.printingTime =
                [read15Number(d[@"printingTime"])
                    doubleValue];

            item.totalFilamentWeight =
                [read15Number(d[@"totalFilamentWeight"])
                    doubleValue];

            item.useMatlStation =
                [read15Number(d[@"useMatlStation"])
                    intValue];

            NSArray *tools =
                read15Array(d[@"gcodeToolDatas"]);

            NSNumber *toolCount =
                read15Number(d[@"gcodeToolCnt"]);

            if (!item.fileName ||
                !item.thumbUrl ||
                !tools ||
                [tools count] > 64 ||
                (toolCount &&
                 [toolCount intValue] !=
                    (int)[tools count])) {

                fnet_freeGcodeList(items, count);
                return FNET_ERROR;
            }

            item.gcodeToolCnt = (int)[tools count];

            if (item.gcodeToolCnt) {
                item.gcodeToolDatas =
                    static_cast<fnet_gcode_tool_data_t *>(
                        calloc(item.gcodeToolCnt,
                            sizeof(fnet_gcode_tool_data_t)));

                if (!item.gcodeToolDatas) {
                    fnet_freeGcodeList(items, count);
                    return FNET_ERROR;
                }
            }

            for (int j = 0;
                 j < item.gcodeToolCnt; ++j) {

                NSDictionary *t = read15Dict(tools[j]);

                if (!t) {
                    fnet_freeGcodeList(items, count);
                    return FNET_ERROR;
                }

                auto &tool = item.gcodeToolDatas[j];

                tool.toolId =
                    [read15Number(t[@"toolID"]) intValue];

                tool.slotId =
                    [read15Number(t[@"slotID"]) intValue];

                tool.materialName =
                    read15Dup(t[@"materialName"]);

                tool.materialColor =
                    read15Dup(t[@"materialColor"]);

                tool.filemanetWeight =
                    [read15Number(t[@"filamentWeight"])
                        doubleValue];

                if (!tool.materialName ||
                    !tool.materialColor) {

                    fnet_freeGcodeList(items, count);
                    return FNET_ERROR;
                }
            }

            fprintf(stderr,
                "[LOCAL FILES] item=%d tools=%d weight=%.2f\n",
                i, item.gcodeToolCnt,
                item.totalFilamentWeight);
        }

        *gcodeDatas = items;
        *gcodeCnt = count;

        fprintf(stderr,
            "[LOCAL FILES] PASSED; count=%d\n", count);

        return FNET_OK;
    }
}
