extern "C" int fnet_wanDevAddCloundJob(
    const char *clientId,
    const char *accessToken,
    const fnet_clound_job_data_t *j,
    fnet_add_clound_job_result_t **out,
    int *outCount,
    int timeout)
{
    if (!out || !outCount)
        return FNET_INVALID_PARAMETER;

    *out = nullptr;
    *outCount = 0;

    if (!job17Enabled()) {
        fprintf(stderr,
            "[SAFETY] Cloud job creation blocked\n");
        return FNET_ERROR;
    }

    if (!clientId || !*clientId ||
        !accessToken || !*accessToken ||
        strpbrk(clientId, "\r\n") ||
        strpbrk(accessToken, "\r\n"))
        return FNET_INVALID_PARAMETER;

    @autoreleasepool {
        if (!job17Validate(j)) {
            fprintf(stderr,
                "[CREATE JOB] Validation failed\n");
            return FNET_INVALID_PARAMETER;
        }

        NSArray *ms = job17Mapping(j);

        if (!ms ||
            !uploadHttpsURL(job17String(j->gcodeStorageUrl)) ||
            !uploadHttpsURL(job17String(j->thumbStorageUrl)))
            return FNET_INVALID_PARAMETER;

        NSString *dev = job17String(j->devIds[0]);

        NSDictionary *fileMeta = @{
            @"name": job17String(j->gcodeName),
            @"contentType": job17String(j->gcodeType),
            @"md5": job17String(j->gcodeMd5),
            @"size": @(j->gcodeSize),
            @"storageUrl": job17String(j->gcodeStorageUrl),
            @"storageKey": job17String(j->gcodeStorageKey)
        };

        NSDictionary *thumbMeta = @{
            @"name": job17String(j->thumbName),
            @"contentType": job17String(j->thumbType),
            @"md5": job17String(j->thumbMd5),
            @"size": @(j->thumbSize),
            @"storageUrl": job17String(j->thumbStorageUrl),
            @"storageKey": job17String(j->thumbStorageKey)
        };

        NSDictionary *request = @{
            @"deviceID": @[dev],
            @"bucket": job17String(j->bucketName),
            @"endpoint": job17String(j->endpoint),
            @"fileMeta": fileMeta,
            @"thumbMeta": thumbMeta,
            @"printNow": @(j->printNow != 0),
            @"levelingBeforePrint":
                @(j->levelingBeforePrint != 0),
            @"flowCalibration": @(j->flowCalibration != 0),
            @"firstLayerInspection":
                @(j->firstLayerInspection != 0),
            @"timeLapseVideo": @(j->timeLapseVideo != 0),
            @"useMs": @(j->useMatlStation != 0),
            @"tCount": @(j->gcodeToolCnt),
            @"ms": ms,
            @"unionId": job17String(j->unionId) ?: @"",
            @"plateNo": @(j->plateNo)
        };

        std::string encoded;

        if (!job17Encode(request, encoded))
            return FNET_ERROR;

        CURL *c = curl_easy_init();

        if (!c) return FNET_ERROR;

        struct curl_slist *headers = nullptr;

        std::string client =
            std::string("clientId: ") + clientId;

        std::string token =
            std::string("token: ") + accessToken;

        std::string zone =
            std::string("X-Time-Zone: ") +
            [[[NSTimeZone localTimeZone] name] UTF8String];

        const char *values[] = {
            "Content-Type: application/json",
            "Accept: application/json",
            "clientType: pc",
            client.c_str(),
            token.c_str(),
            zone.c_str()
        };

        for (const char *v : values) {
            auto *next = curl_slist_append(headers, v);

            if (!next) {
                curl_slist_free_all(headers);
                curl_easy_cleanup(c);
                return FNET_ERROR;
            }

            headers = next;
        }

        {
            std::lock_guard<std::mutex> guard(job17Mutex);

            if (!job21.reserve(
                j->devIds[0], job21Now())) {
                fprintf(stderr,
                    "[SAFETY] Job creation blocked by lifecycle\n");

                curl_slist_free_all(headers);
                curl_easy_cleanup(c);
                return FNET_ERROR;
            }

            // Job reservation is active.
        }

        std::string response;

        uploadSecure(c,
            timeout > 0 ? timeout : 60000L);

        curl_easy_setopt(c, CURLOPT_URL,
            "https://api.voxelshare.com"
            "/api/v2/external/truck/slicer/cloud_job");

        curl_easy_setopt(c, CURLOPT_USERAGENT,
            "Flash Studio/1.7.15");

        curl_easy_setopt(c, CURLOPT_HTTPHEADER, headers);
        curl_easy_setopt(c, CURLOPT_POST, 1L);

        curl_easy_setopt(c, CURLOPT_POSTFIELDS,
            encoded.data());

        curl_easy_setopt(c, CURLOPT_POSTFIELDSIZE_LARGE,
            (curl_off_t)encoded.size());

        curl_easy_setopt(c, CURLOPT_WRITEFUNCTION,
            uploadResponse);

        curl_easy_setopt(c, CURLOPT_WRITEDATA,
            &response);

        fprintf(stderr,
            "[CREATE JOB] POST; printNow=%d tools=%d\n",
            j->printNow, j->gcodeToolCnt);

        CURLcode rc = curl_easy_perform(c);

        long http = 0;

        curl_easy_getinfo(
            c, CURLINFO_RESPONSE_CODE, &http);

        curl_slist_free_all(headers);
        curl_easy_cleanup(c);

        fprintf(stderr,
            "[CREATE JOB] HTTP %ld curl=%d bytes=%zu\n",
            http, int(rc), response.size());

        int result = uploadResult(rc, http);

        if (result != FNET_OK) {
            fprintf(stderr,
                "[SAFETY] Check printer before retrying\n");
            return result;
        }

        id root = [NSJSONSerialization
            JSONObjectWithData:
                [NSData dataWithBytes:response.data()
                               length:response.size()]
            options:0 error:nullptr];

        if (![root isKindOfClass:[NSDictionary class]] ||
            ![root[@"code"] isKindOfClass:[NSNumber class]])
            return FNET_ERROR;

        int code = [root[@"code"] intValue];

        fprintf(stderr,
            "[CREATE JOB] API code=%d\n", code);

        if (code != 0) return FNET_ERROR;

        id data = root[@"data"];

        if (![data isKindOfClass:[NSDictionary class]])
            return FNET_ERROR;

        id successes = data[@"startResult"];
        id errors = data[@"startError"];

        NSString *jobId = nil;
        NSNumber *error = nil;

        if ([successes isKindOfClass:[NSDictionary class]])
            jobId = successes[dev];

        if ([errors isKindOfClass:[NSDictionary class]])
            error = errors[dev];

        bool success =
            [jobId isKindOfClass:[NSString class]] &&
            [jobId length] > 0;

        if (!success &&
            ![error isKindOfClass:[NSNumber class]]) {
            fprintf(stderr,
                "[CREATE JOB] Unknown result structure\n");
            return FNET_ERROR;
        }

        auto *r =
            static_cast<fnet_add_clound_job_result_t *>(
                calloc(1, sizeof(
                    fnet_add_clound_job_result_t)));

        if (!r) return FNET_ERROR;

        r->devId = strdup(j->devIds[0]);

        if (success) {
            r->jobId = strdup([jobId UTF8String]);
            r->error = FNET_ADD_CLOUND_JOB_OK;
        } else {
            switch ([error intValue]) {
                case 0x1adbf:
                    r->error =
                        FNET_ADD_CLOUND_JOB_DEVICE_BUSY;
                    break;
                case 0x1adb3:
                    r->error =
                        FNET_ADD_CLOUND_JOB_DEVICE_NOT_FOUND;
                    break;
                case 0x1adb6:
                    r->error =
                        FNET_ADD_CLOUND_JOB_SERVER_INTERNAL_ERROR;
                    break;
                default:
                    r->error =
                        FNET_ADD_CLOUND_JOB_UNKNOWN_ERROR;
            }
        }

        if (!r->devId || (success && !r->jobId)) {
            fnet_freeAddCloudJobResults(r, 1);
            return FNET_ERROR;
        }

        if (success) {
            std::lock_guard<std::mutex> guard(job17Mutex);
            job21.created(r->jobId);

            fprintf(stderr,
                "[CREATE JOB] PASSED; jobID received\n");
        } else {
            fprintf(stderr,
                "[CREATE JOB] Device error=%d\n",
                [error intValue]);
        }

        *out = r;
        *outCount = 1;

        return FNET_OK;
    }
}
