#include <array>
#include <set>
#include <vector>
#include <climits>

using WanDeviceRow = std::array<std::string, 12>;

static bool readWanField(
    NSDictionary *obj,
    NSString *key,
    std::string &out
) {
    id value = obj[key];
    if (!value || value == [NSNull null]) {
        out.clear();
        return true;
    }
    if (![value isKindOfClass:[NSString class]])
        return false;

    const char *str = [value UTF8String];
    if (!str) return false;

    out = str;
    return true;
}

static bool parseWanDevice(id obj, WanDeviceRow &row) {
    if (![obj isKindOfClass:[NSDictionary class]])
        return false;

    NSArray *keys = @[
        @"deviceID", @"name", @"model", @"image",
        @"status", @"location", @"sn", @"gTopic"
    ];

    for (int i = 0; i < 8; ++i)
        if (!readWanField(obj, keys[i], row[i]))
            return false;

    if (row[0].empty() || row[2].empty())
        return false;

    id update = obj[@"upgradingInfo"];

    if ([update isKindOfClass:[NSDictionary class]]) {
        NSArray *updateKeys = @[
            @"status", @"title", @"content", @"tips"
        ];

        for (int i = 0; i < 4; ++i)
            if (!readWanField(update, updateKeys[i], row[i+8]))
                return false;
    } else if (update && update != [NSNull null]) {
        return false;
    }

    return true;
}

static std::array<char **, 12> wanFields(
    fnet_wan_dev_info_t &d
) {
    return {
        &d.devId, &d.name, &d.model, &d.imageUrl,
        &d.status, &d.location, &d.serialNumber,
        &d.devTopic, &d.updateInfo.status,
        &d.updateInfo.title, &d.updateInfo.content,
        &d.updateInfo.tips
    };
}

extern "C" void fnet_freeWanDevList(
    fnet_wan_dev_info_t *infos,
    int count
) {
    if (!infos) return;

    for (int i = 0; i < count; ++i)
        for (auto field : wanFields(infos[i]))
            free(*field);

    free(infos);
}

extern "C" int fnet_getWanDevList(
    const char *clientId,
    const char *accessToken,
    long long appId,
    long long platId,
    fnet_wan_dev_info_t **infos,
    int *devCnt,
    int timeout
) {
    if (!infos || !devCnt)
        return FNET_INVALID_PARAMETER;

    *infos = nullptr;
    *devCnt = 0;

    if (!clientId || !accessToken ||
        !*clientId || !*accessToken ||
        strpbrk(clientId, "\r\n") ||
        strpbrk(accessToken, "\r\n"))
        return FNET_INVALID_PARAMETER;

    try {
        std::vector<WanDeviceRow> rows;
        std::set<std::string> ids;

        auto deadline = std::chrono::steady_clock::now()
            + std::chrono::milliseconds(
                timeout > 0 ? timeout : 15000);

        bool finished = false;

        for (int page = 1; page <= 100; ++page) {
            @autoreleasepool {
                auto remaining =
                    std::chrono::duration_cast<
                        std::chrono::milliseconds>(
                            deadline -
                            std::chrono::steady_clock::now()
                        ).count();

                if (remaining <= 0)
                    return FNET_TIMEOUT;

                std::string url =
                    "https://api.voxelshare.com"
                    "/api/v2/external/truck/device/list"
                    "?currentPage=" + std::to_string(page)
                    + "&pageSize=100&appId="
                    + std::to_string(appId)
                    + "&platform="
                    + std::to_string(platId);

                std::string body;
                long status = 0;

                auto rc = requestProfile(
                    accessToken, int(remaining),
                    body, status, nullptr,
                    url.c_str(), clientId);

                fprintf(stderr,
                    "[DEVICES] Page %d; HTTP %ld; curl %d\n",
                    page, status, int(rc));

                if (rc != CURLE_OK)
                    return FNET_ERROR;

                if (status == 401)
                    return FNET_UNAUTHORIZED;

                if (status != 200)
                    return FNET_ERROR;

                id root = [NSJSONSerialization
                    JSONObjectWithData:[NSData
                        dataWithBytes:body.data()
                        length:body.size()]
                    options:0 error:nullptr];

                if (![root isKindOfClass:[NSDictionary class]])
                    return FNET_ERROR;

                id code = root[@"code"];
                if (![code isKindOfClass:[NSNumber class]] ||
                    [code longLongValue] != 0)
                    return FNET_ERROR;

                id data = root[@"data"];
                if (![data isKindOfClass:[NSDictionary class]])
                    return FNET_ERROR;

                id list = data[@"detail"];
                id next = data[@"next"];

                if (![list isKindOfClass:[NSArray class]] ||
                    ![next isKindOfClass:[NSNumber class]] ||
                    [list count] > 100)
                    return FNET_ERROR;

                for (id obj in list) {
                    WanDeviceRow row{};

                    if (!parseWanDevice(obj, row)) {
                        fprintf(stderr,
                            "[DEVICES] Invalid device structure\n");
                        return FNET_ERROR;
                    }

                    if (!ids.insert(row[0]).second) {
                        fprintf(stderr,
                            "[DEVICES] Duplicate device ID\n");
                        return FNET_ERROR;
                    }

                    rows.push_back(std::move(row));
                }

                if (![next boolValue]) {
                    finished = true;
                    break;
                }

                if ([list count] == 0)
                    return FNET_ERROR;
            }
        }

        if (!finished)
            return FNET_ERROR;

        if (rows.empty()) {
            fprintf(stderr,
                "[DEVICES] EMPTY LIST PASSED\n");
            return FNET_OK;
        }

        auto *result = static_cast<fnet_wan_dev_info_t *>(
            calloc(rows.size(), sizeof(fnet_wan_dev_info_t)));

        if (!result)
            return FNET_ERROR;

        for (size_t i = 0; i < rows.size(); ++i) {
            auto fields = wanFields(result[i]);

            for (size_t j = 0; j < fields.size(); ++j) {
                *fields[j] = strdup(rows[i][j].c_str());

                if (!*fields[j]) {
                    fnet_freeWanDevList(result, int(rows.size()));
                    return FNET_ERROR;
                }
            }
        }

        *infos = result;
        *devCnt = int(rows.size());

        fprintf(stderr,
            "[DEVICES] FULL LIST PASSED; count: %d\n",
            *devCnt);

        return FNET_OK;

    } catch (...) {
        return FNET_ERROR;
    }
}
