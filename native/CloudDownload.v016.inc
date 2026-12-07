struct Download15Progress {
    fnet_progress_callback_t callback;
    void *data;
};

static int download15Progress(
    void *ctx,
    curl_off_t total,
    curl_off_t now,
    curl_off_t,
    curl_off_t)
{
    auto *p = static_cast<Download15Progress *>(ctx);

    return p->callback
        ? p->callback(
            (long long)now,
            (long long)total,
            p->data)
        : 0;
}

static size_t download15Memory(
    char *ptr, size_t size,
    size_t count, void *ctx)
{
    constexpr size_t limit = 64 * 1024 * 1024;

    auto &body = *static_cast<std::string *>(ctx);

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

static CURL *download15Setup(
    const char *url,
    Download15Progress *progress,
    int connectTimeout,
    int timeout)
{
    if (!url || strncmp(url, "https://", 8) != 0)
        return nullptr;

    static const CURLcode initialized =
        curl_global_init(CURL_GLOBAL_DEFAULT);

    if (initialized != CURLE_OK)
        return nullptr;

    CURL *c = curl_easy_init();

    if (!c) return nullptr;

    curl_easy_setopt(c, CURLOPT_URL, url);
    curl_easy_setopt(c, CURLOPT_FOLLOWLOCATION, 1L);
    curl_easy_setopt(c, CURLOPT_MAXREDIRS, 5L);
    curl_easy_setopt(c, CURLOPT_PROTOCOLS,
        (long)CURLPROTO_HTTPS);
    curl_easy_setopt(c, CURLOPT_REDIR_PROTOCOLS,
        (long)CURLPROTO_HTTPS);
    curl_easy_setopt(c, CURLOPT_SSL_VERIFYPEER, 1L);
    curl_easy_setopt(c, CURLOPT_SSL_VERIFYHOST, 2L);
    curl_easy_setopt(c, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(c, CURLOPT_FAILONERROR, 1L);

    curl_easy_setopt(c, CURLOPT_CONNECTTIMEOUT_MS,
        (long)(connectTimeout > 0
            ? connectTimeout : 15000));

    curl_easy_setopt(c, CURLOPT_TIMEOUT_MS,
        (long)(timeout > 0
            ? timeout : 120000));

    curl_easy_setopt(c, CURLOPT_NOPROGRESS,
        progress->callback ? 0L : 1L);

    curl_easy_setopt(c, CURLOPT_XFERINFOFUNCTION,
        download15Progress);

    curl_easy_setopt(c, CURLOPT_XFERINFODATA,
        progress);

    return c;
}

extern "C" void fnet_freeFileData(
    fnet_file_data_t *data)
{
    if (!data) return;
    free(data->data);
    free(data);
}

extern "C" int fnet_downloadFileMem(
    const char *url,
    fnet_file_data_t **fileData,
    fnet_progress_callback_t callback,
    void *callbackData,
    int msConnectTimeout,
    int msTimeout)
{
    if (!fileData)
        return FNET_INVALID_PARAMETER;

    *fileData = nullptr;

    Download15Progress progress {
        callback, callbackData
    };

    CURL *c = download15Setup(
        url, &progress,
        msConnectTimeout, msTimeout);

    if (!c) return FNET_ERROR;

    std::string body;

    curl_easy_setopt(c, CURLOPT_WRITEFUNCTION,
        download15Memory);

    curl_easy_setopt(c, CURLOPT_WRITEDATA, &body);

    CURLcode rc = curl_easy_perform(c);

    long status = 0;

    curl_easy_getinfo(c, CURLINFO_RESPONSE_CODE,
        &status);

    curl_easy_cleanup(c);

    fprintf(stderr,
        "[DOWNLOAD MEM] HTTP %ld; curl %d; bytes=%zu\n",
        status, int(rc), body.size());

    if (rc != CURLE_OK ||
        status != 200 || body.empty())
        return FNET_ERROR;

    auto *result = static_cast<fnet_file_data_t *>(
        calloc(1, sizeof(fnet_file_data_t)));

    if (!result) return FNET_ERROR;

    result->data =
        static_cast<char *>(malloc(body.size() + 1));

    if (!result->data) {
        free(result);
        return FNET_ERROR;
    }

    memcpy(result->data, body.data(), body.size());

    result->data[body.size()] = '\0';
    result->size = (unsigned int)body.size();

    *fileData = result;

    return FNET_OK;
}

extern "C" int fnet_downloadFileDisk(
    const char *url,
    const char *saveName,
    fnet_progress_callback_t callback,
    void *callbackData,
    int msConnectTimeout,
    int msTimeout)
{

    fprintf(stderr,
        "[DOWNLOAD DISK] called; path=%s\n",
        saveName ? saveName : "(null)");

    if (!saveName || !*saveName)
        return FNET_INVALID_PARAMETER;

    Download15Progress progress {
        callback, callbackData
    };

    CURL *c = download15Setup(
        url, &progress,
        msConnectTimeout, msTimeout);

    if (!c) return FNET_ERROR;

    std::string temp =
        std::string(saveName) + ".part.XXXXXX";

    int fd = mkstemp(temp.data());

    if (fd < 0) {
        curl_easy_cleanup(c);
        return FNET_ERROR;
    }

    FILE *file = fdopen(fd, "wb");

    if (!file) {
        close(fd);
        unlink(temp.c_str());
        curl_easy_cleanup(c);
        return FNET_ERROR;
    }

    curl_easy_setopt(c, CURLOPT_WRITEDATA, file);

    CURLcode rc = curl_easy_perform(c);

    long status = 0;

    curl_easy_getinfo(c, CURLINFO_RESPONSE_CODE,
        &status);

    curl_easy_cleanup(c);

    int closed = fclose(file);

    fprintf(stderr,
        "[DOWNLOAD DISK] HTTP %ld; curl %d\n",
        status, int(rc));

    if (rc != CURLE_OK ||
        status != 200 ||
        closed != 0 ||
        rename(temp.c_str(), saveName) != 0) {

        unlink(temp.c_str());
        return FNET_ERROR;
    }

    return FNET_OK;
}
