#include <sys/stat.h>
#include <ctime>
#include <climits>
#include <memory>

// The upload and its surrounding DirectCloud action execute on the same thread.
static thread_local char uploadTrace[512] = {};

extern "C" const char *ff_upload_trace()
{
    return uploadTrace;
}

static void recordUploadStage(const char *stage, CURLcode rc, long http)
{
    size_t used = std::strlen(uploadTrace);
    std::snprintf(uploadTrace + used, sizeof(uploadTrace) - used,
                  "%s%s: curl=%d HTTP=%ld", used ? "; " : "",
                  stage, static_cast<int>(rc), http);
}

static size_t uploadResponse(
    char *ptr, size_t size, size_t count, void *data)
{
    size_t n = size * count;
    auto *s = static_cast<std::string *>(data);

    if (n > 4 * 1024 * 1024 ||
        s->size() > 4 * 1024 * 1024 - n)
        return 0;

    s->append(ptr, n);
    return n;
}

static int uploadResult(CURLcode rc, long http)
{
    if (rc == CURLE_ABORTED_BY_CALLBACK)
        return FNET_ABORTED_BY_CALLBACK;

    if (rc == CURLE_OPERATION_TIMEDOUT)
        return FNET_TIMEOUT;

    if (http == 401 || http == 403)
        return FNET_UNAUTHORIZED;

    return rc == CURLE_OK && http >= 200 && http < 300
        ? FNET_OK : FNET_ERROR;
}

static void uploadSecure(CURL *c, long timeout)
{
    curl_easy_setopt(c, CURLOPT_SSL_VERIFYPEER, 1L);
    curl_easy_setopt(c, CURLOPT_SSL_VERIFYHOST, 2L);
    curl_easy_setopt(c, CURLOPT_FOLLOWLOCATION, 0L);
    curl_easy_setopt(c, CURLOPT_PROTOCOLS, CURLPROTO_HTTPS);
    curl_easy_setopt(c, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(c, CURLOPT_CONNECTTIMEOUT_MS, 15000L);
    curl_easy_setopt(c, CURLOPT_TIMEOUT_MS, timeout);
}

struct UploadProgress014 {
    const fnet_send_gcode_data_t *request;
    long long offset;
    long long total;
};

static int uploadProgress014(
    void *data,
    curl_off_t,
    curl_off_t,
    curl_off_t,
    curl_off_t now)
{
    auto *p = static_cast<UploadProgress014 *>(data);

    if (!p->request->callback)
        return 0;

    return p->request->callback(
        p->offset + now,
        p->total,
        p->request->callbackData);
}

static bool uploadHttpsURL(NSString *value)
{
    if (![value isKindOfClass:[NSString class]])
        return false;

    NSURL *url = [NSURL URLWithString:value];

    return [[[url scheme] lowercaseString]
                isEqualToString:@"https"] &&
           [[url host] length] > 0 &&
           [url user] == nil &&
           [url password] == nil;
}

static int uploadPut014(
    NSString *url,
    FILE *file,
    long long size,
    UploadProgress014 *progress,
    long timeout,
    const char *label)
{
    if (!uploadHttpsURL(url))
        return FNET_INVALID_PARAMETER;

    CURL *c = curl_easy_init();

    if (!c)
        return FNET_ERROR;

    std::string response;

    uploadSecure(c, timeout);

    curl_easy_setopt(c, CURLOPT_URL, [url UTF8String]);
    curl_easy_setopt(c, CURLOPT_UPLOAD, 1L);
    curl_easy_setopt(c, CURLOPT_READDATA, file);
    curl_easy_setopt(c, CURLOPT_INFILESIZE_LARGE,
                     static_cast<curl_off_t>(size));

    curl_easy_setopt(c, CURLOPT_WRITEFUNCTION, uploadResponse);
    curl_easy_setopt(c, CURLOPT_WRITEDATA, &response);

    curl_easy_setopt(c, CURLOPT_NOPROGRESS, 0L);
    curl_easy_setopt(c, CURLOPT_XFERINFOFUNCTION, uploadProgress014);
    curl_easy_setopt(c, CURLOPT_XFERINFODATA, progress);

    CURLcode rc = curl_easy_perform(c);

    long http = 0;
    curl_easy_getinfo(c, CURLINFO_RESPONSE_CODE, &http);

    curl_easy_cleanup(c);
    recordUploadStage(label, rc, http);

    fprintf(stderr,
        "[UPLOAD] %s: HTTP %ld; curl=%d; bytes=%lld\n",
        label, http, (int)rc, size);

    return uploadResult(rc, http);
}

static NSString *uploadStorageURL(
    NSString *endpoint,
    NSString *bucket,
    NSString *key)
{
    NSMutableArray *parts = [NSMutableArray array];

    NSCharacterSet *allowed =
        [NSCharacterSet characterSetWithCharactersInString:
            @"ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz"
             "0123456789-._~"];

    for (NSString *part in
         [key componentsSeparatedByString:@"/"]) {

        NSString *escaped =
            [part stringByAddingPercentEncodingWithAllowedCharacters:
                allowed];

        if (!escaped)
            return nil;

        [parts addObject:escaped];
    }

    return [NSString stringWithFormat:
        @"https://%@.%@/%@",
        bucket, endpoint,
        [parts componentsJoinedByString:@"/"]];
}

extern "C" void fnet_freeCloundGcodeData(
    fnet_clound_gcode_data_t *data)
{
    if (!data)
        return;

    free(data->bucketName);
    free(data->endpoint);
    free(data->gcodeStorageKey);
    free(data->gcodeStorageUrl);
    free(data->thumbStorageKey);
    free(data->thumbStorageUrl);
    free(data);
}

extern "C" int fnet_wanDevSendGcodeClound(
    const char *clientId,
    const char *accessToken,
    const fnet_send_gcode_data_t *request,
    fnet_clound_gcode_data_t **result,
    int msTimeout)
{
    uploadTrace[0] = 0;
    if (!result)
        return FNET_INVALID_PARAMETER;

    *result = nullptr;

    const char *enabled = getenv("FLASHNETWORK_UPLOAD_ONLY");

    if (!enabled || strcmp(enabled, "1") != 0)
        return FNET_ERROR;

    if (!clientId || !*clientId ||
        !accessToken || !*accessToken ||
        !request ||
        !request->gcodeFilePath ||
        !request->thumbFilePath ||
        !request->gcodeDstName)
        return FNET_INVALID_PARAMETER;

    @autoreleasepool {

        std::unique_ptr<FILE, decltype(&fclose)> gcode(
            fopen(request->gcodeFilePath, "rb"), fclose);

        std::unique_ptr<FILE, decltype(&fclose)> thumb(
            fopen(request->thumbFilePath, "rb"), fclose);

        if (!gcode || !thumb)
            return FNET_GCODE_NOT_FOUND;

        struct stat gs{}, ts{};

        if (fstat(fileno(gcode.get()), &gs) ||
            fstat(fileno(thumb.get()), &ts) ||
            !S_ISREG(gs.st_mode) ||
            !S_ISREG(ts.st_mode) ||
            gs.st_size <= 0 ||
            ts.st_size <= 0 ||
            gs.st_size > LLONG_MAX - ts.st_size)
            return FNET_INVALID_PARAMETER;

        NSString *name =
            [[NSString stringWithUTF8String:request->gcodeDstName]
                lastPathComponent];

        if (![name length] ||
            [name isEqualToString:@"."] ||
            [name isEqualToString:@".."])
            return FNET_INVALID_PARAMETER;

        NSString *uuid =
            [[[NSUUID UUID] UUIDString] lowercaseString];

        time_t now = time(nullptr);
        struct tm utc{};
        gmtime_r(&now, &utc);

        NSString *folder = [NSString stringWithFormat:
            @"slicer-%d-%d", utc.tm_year + 1900, utc.tm_mon + 1];

        NSString *prefix = [NSString stringWithFormat:
            @"%llx-%@", (unsigned long long)now, uuid];

        NSString *gkey = [NSString stringWithFormat:
            @"%@/gcodeFile/%@-%@", folder, prefix, name];

        NSString *tkey = [NSString stringWithFormat:
            @"%@/thumbFile/%@-%@.png",
            folder, prefix, [name stringByDeletingPathExtension]];

        NSDictionary *payload = @{
            @"opType": @"common",
            @"keys": @[gkey, tkey]
        };

        NSData *json =
            [NSJSONSerialization dataWithJSONObject:payload
                options:0 error:nil];

        if (!json)
            return FNET_ERROR;

        CURL *c = curl_easy_init();

        if (!c)
            return FNET_ERROR;

        struct curl_slist *headers = nullptr;

        headers = curl_slist_append(headers,
            "Content-Type: application/json");

        headers = curl_slist_append(headers,
            "clientType: pc");

        std::string clientHeader =
            std::string("clientId: ") + clientId;

        std::string tokenHeader =
            std::string("token: ") + accessToken;

        headers = curl_slist_append(headers, clientHeader.c_str());
        headers = curl_slist_append(headers, tokenHeader.c_str());

        long timeout =
            msTimeout > 600000 ? msTimeout : 600000L;

        std::string response;

        uploadSecure(c, 60000L);

        curl_easy_setopt(c, CURLOPT_URL,
            "https://api.voxelshare.com/api/v2/external/truck/device/upload/config");

        curl_easy_setopt(c, CURLOPT_HTTPHEADER, headers);
        curl_easy_setopt(c, CURLOPT_USERAGENT, "Flash Studio/1.7.15");

        curl_easy_setopt(c, CURLOPT_POST, 1L);
        curl_easy_setopt(c, CURLOPT_POSTFIELDS, [json bytes]);
        curl_easy_setopt(c, CURLOPT_POSTFIELDSIZE_LARGE,
            static_cast<curl_off_t>([json length]));

        curl_easy_setopt(c, CURLOPT_WRITEFUNCTION, uploadResponse);
        curl_easy_setopt(c, CURLOPT_WRITEDATA, &response);

        UploadProgress014 configProgress{request, 0, 0};
        curl_easy_setopt(c, CURLOPT_NOPROGRESS, 0L);
        curl_easy_setopt(c, CURLOPT_XFERINFOFUNCTION, uploadProgress014);
        curl_easy_setopt(c, CURLOPT_XFERINFODATA, &configProgress);

        CURLcode rc = curl_easy_perform(c);

        long http = 0;
        curl_easy_getinfo(c, CURLINFO_RESPONSE_CODE, &http);

        curl_slist_free_all(headers);
        curl_easy_cleanup(c);
        recordUploadStage("config", rc, http);

        fprintf(stderr,
            "[UPLOAD CONFIG] HTTP %ld; curl=%d; bytes=%zu\n",
            http, (int)rc, response.size());

        int ret = uploadResult(rc, http);

        if (ret != FNET_OK)
            return ret;

        NSData *body = [NSData dataWithBytes:response.data()
                                      length:response.size()];

        id root = [NSJSONSerialization JSONObjectWithData:body
                        options:0 error:nil];

        if (![root isKindOfClass:[NSDictionary class]] ||
            ![root[@"code"] isKindOfClass:[NSNumber class]])
            return FNET_ERROR;

        if ([root[@"code"] intValue] != 0) {

            fprintf(stderr,
                "[UPLOAD CONFIG] API code=%d\n",
                [root[@"code"] intValue]);

            return FNET_ERROR;
        }

        id data = root[@"data"];

        if (![data isKindOfClass:[NSDictionary class]])
            return FNET_ERROR;

        NSString *endpoint = data[@"endpoint"];
        NSString *bucket = data[@"bucket"];
        NSDictionary *keys = data[@"keyMap"];

        if (![endpoint isKindOfClass:[NSString class]] ||
            ![bucket isKindOfClass:[NSString class]] ||
            ![keys isKindOfClass:[NSDictionary class]])
            return FNET_ERROR;

        NSString *gurl = keys[gkey];
        NSString *turl = keys[tkey];

        if (!uploadHttpsURL(gurl) || !uploadHttpsURL(turl)) {
            fprintf(stderr,
                "[UPLOAD CONFIG] Invalid signed URLs\n");
            return FNET_ERROR;
        }

        NSString *gstorage =
            uploadStorageURL(endpoint, bucket, gkey);

        NSString *tstorage =
            uploadStorageURL(endpoint, bucket, tkey);

        if (!uploadHttpsURL(gstorage) ||
            !uploadHttpsURL(tstorage))
            return FNET_ERROR;

        fprintf(stderr,
            "[UPLOAD CONFIG] PASSED; two signed HTTPS URLs\n");

        UploadProgress014 progress{
            request, 0, gs.st_size + ts.st_size
        };

        ret = uploadPut014(
            gurl, gcode.get(), gs.st_size,
            &progress, timeout, "3MF");

        if (ret != FNET_OK)
            return ret;

        progress.offset = gs.st_size;

        ret = uploadPut014(
            turl, thumb.get(), ts.st_size,
            &progress, timeout, "PNG");

        if (ret != FNET_OK)
            return ret;

        auto *out = static_cast<fnet_clound_gcode_data_t *>(
            calloc(1, sizeof(fnet_clound_gcode_data_t)));

        if (!out)
            return FNET_ERROR;

        out->bucketName = strdup([bucket UTF8String]);
        out->endpoint = strdup([endpoint UTF8String]);
        out->gcodeStorageKey = strdup([gkey UTF8String]);
        out->gcodeStorageUrl = strdup([gstorage UTF8String]);
        out->thumbStorageKey = strdup([tkey UTF8String]);
        out->thumbStorageUrl = strdup([tstorage UTF8String]);

        if (!out->bucketName || !out->endpoint ||
            !out->gcodeStorageKey || !out->gcodeStorageUrl ||
            !out->thumbStorageKey || !out->thumbStorageUrl) {

            fnet_freeCloundGcodeData(out);
            return FNET_ERROR;
        }

        *result = out;

        fprintf(stderr,
            "[UPLOAD] BOTH FILES UPLOADED; PASSED\n");

        return FNET_OK;
    }
}


#include "CloudJobs.v021.inc"
