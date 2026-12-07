#include "OAuthConfig.v091.inc"

extern "C" void fnet_freeToken(fnet_token_data_t *t) {
    if (!t) return;
    free(t->accessToken);
    free(t->refreshToken);
    free(t);
}

static size_t refreshWrite(
    char *ptr, size_t size, size_t count, void *ctx
) {
    auto *body = static_cast<std::string *>(ctx);
    size_t n = size * count;
    if (n > 4194304 || body->size() > 4194304-n)
        return 0;
    try {
        body->append(ptr,n);
        return n;
    } catch (...) {
        return 0;
    }
}

extern "C" int fnet_refreshToken(
    const char *refreshToken,
    const char *language,
    fnet_token_data_t **out,
    char **message,
    int timeout
) {
    if (message) *message = nullptr;
    if (!out) return FNET_INVALID_PARAMETER;
    *out = nullptr;

    if (!refreshToken || !*refreshToken)
        return FNET_INVALID_PARAMETER;

    if (language && strpbrk(language,"\r\n"))
        return FNET_INVALID_PARAMETER;

    @autoreleasepool {
        fprintf(stderr,"[TOKEN] Refresh requested\n");

        static const auto init =
            curl_global_init(CURL_GLOBAL_DEFAULT);

        if (init != CURLE_OK)
            return FNET_ERROR;

        std::unique_ptr<CURL,decltype(&curl_easy_cleanup)>
            curl(curl_easy_init(),curl_easy_cleanup);

        if (!curl) return FNET_ERROR;

        char *encodedToken =
            curl_easy_escape(curl.get(),refreshToken,0);

        char *encodedClient =
            curl_easy_escape(curl.get(),OAuthClientId,0);

        if (!encodedToken || !encodedClient) {
            curl_free(encodedToken);
            curl_free(encodedClient);
            return FNET_ERROR;
        }

        std::string url =
            "https://auth.voxelshare.com/oauth/token"
            "?grant_type=refresh_token&client_id=";

        url += encodedClient;
        url += "&refresh_token=";
        url += encodedToken;

        curl_free(encodedToken);
        curl_free(encodedClient);

        std::string body;
        std::string lang = "Accept-Language: ";
        lang += language && *language ? language : "en-US";

        curl_slist *headers = nullptr;
        headers = curl_slist_append(
            headers,"Accept: application/json");
        if (!headers) return FNET_ERROR;

        auto *updated = curl_slist_append(headers,lang.c_str());
        if (!updated) {
            curl_slist_free_all(headers);
            return FNET_ERROR;
        }
        headers = updated;

        curl_easy_setopt(curl.get(),CURLOPT_URL,url.c_str());
        curl_easy_setopt(curl.get(),CURLOPT_HTTPHEADER,headers);
        curl_easy_setopt(curl.get(),CURLOPT_USERAGENT,
            "FlashNetwork-ARM64/0.9.1");
        curl_easy_setopt(curl.get(),CURLOPT_POST,1L);
        curl_easy_setopt(curl.get(),CURLOPT_POSTFIELDS,"");
        curl_easy_setopt(curl.get(),CURLOPT_POSTFIELDSIZE,0L);
        curl_easy_setopt(curl.get(),CURLOPT_SSL_VERIFYPEER,1L);
        curl_easy_setopt(curl.get(),CURLOPT_SSL_VERIFYHOST,2L);
        curl_easy_setopt(curl.get(),CURLOPT_FOLLOWLOCATION,0L);
        curl_easy_setopt(curl.get(),CURLOPT_NOSIGNAL,1L);
        curl_easy_setopt(curl.get(),CURLOPT_TIMEOUT_MS,
            long(timeout > 0 ? timeout : 15000));
        curl_easy_setopt(curl.get(),CURLOPT_WRITEFUNCTION,
            refreshWrite);
        curl_easy_setopt(curl.get(),CURLOPT_WRITEDATA,&body);

        CURLcode rc = curl_easy_perform(curl.get());
        long status = 0;
        curl_easy_getinfo(curl.get(),CURLINFO_RESPONSE_CODE,&status);
        curl_easy_setopt(curl.get(),CURLOPT_HTTPHEADER,nullptr);
        curl_slist_free_all(headers);

        fprintf(stderr,"[TOKEN] HTTP %ld; curl %d\n",status,int(rc));

        if (rc == CURLE_OPERATION_TIMEDOUT)
            return FNET_TIMEOUT;

        if (rc != CURLE_OK)
            return FNET_ERROR;

        id root = [NSJSONSerialization
            JSONObjectWithData:[NSData
                dataWithBytes:body.data()
                length:body.size()]
            options:0 error:nullptr];

        if (![root isKindOfClass:[NSDictionary class]])
            return FNET_ERROR;

        id error = root[@"error"];

        if ([error isKindOfClass:[NSString class]]) {
            if ([error isEqualToString:@"invalid_grant"]) {
                fprintf(stderr,"[TOKEN] Refresh rejected\n");
                return FNET_UNAUTHORIZED;
            }
            if ([error isEqualToString:@"invalid_validation"])
                return FNET_INVALID_VALIDATION;

            return FNET_ERROR;
        }

        if (status != 200)
            return FNET_ERROR;

        NSString *access = root[@"access_token"];
        NSString *refresh = root[@"refresh_token"];
        NSNumber *expires = root[@"expires_in"];

        if (![access isKindOfClass:[NSString class]] ||
            ![refresh isKindOfClass:[NSString class]] ||
            ![expires isKindOfClass:[NSNumber class]] ||
            [access length]==0 || [refresh length]==0 ||
            [expires longLongValue]<=0 ||
            [expires longLongValue]>INT_MAX)
            return FNET_ERROR;

        auto *t = static_cast<fnet_token_data_t *>(
            calloc(1,sizeof(fnet_token_data_t)));

        if (!t) return FNET_ERROR;

        t->accessToken = strdup([access UTF8String]);
        t->refreshToken = strdup([refresh UTF8String]);
        t->expiresIn = [expires intValue];

        if (!t->accessToken || !t->refreshToken) {
            fnet_freeToken(t);
            return FNET_ERROR;
        }

        *out = t;
        fprintf(stderr,
            "[TOKEN] REFRESH PASSED; expires in %d seconds\n",
            t->expiresIn);

        return FNET_OK;
    }
}
