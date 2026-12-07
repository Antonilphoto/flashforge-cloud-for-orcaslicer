#include <mutex>
#include <unordered_map>
#include <cctype>

static std::mutex wanModelMutex;
static std::unordered_map<std::string,int> wanModelCache;

static int wanModelPid(const char *model) {
    std::string normalized;

    if (!model) return 0;

    for (unsigned char c : std::string(model)) {
        if (std::isalnum(c))
            normalized += char(std::tolower(c));
    }

    if (normalized=="creator5pro" ||
        normalized=="flashforgecreator5pro" ||
        normalized=="c5p")
        return 0x0029;

    return 0;
}

static int cachedWanPid(const char *devId) {
    std::lock_guard<std::mutex> lock(wanModelMutex);

    auto it=wanModelCache.find(devId);

    return it==wanModelCache.end() ? 0 : it->second;
}

extern "C" int fnet_getWanDevList(
    const char *clientId,
    const char *accessToken,
    long long appId,
    long long platId,
    fnet_wan_dev_info_t **infos,
    int *count,
    int timeout
) {
    int ret=wanGetDevListOriginal(
        clientId,accessToken,appId,platId,
        infos,count,timeout);

    if (ret==FNET_OK && infos && count) {
        std::unordered_map<std::string,int> next;

        if (*infos) {
            for (int i=0;i<*count;i++) {
                auto &d=(*infos)[i];
                int pid=wanModelPid(d.model);

                if (d.devId && pid>0) {
                    next[d.devId]=pid;

                    fprintf(stderr,
                        "[MODEL] Creator 5 Pro; PID=%d\n",
                        pid);
                }
            }
        }

        std::lock_guard<std::mutex> lock(wanModelMutex);
        wanModelCache.swap(next);
    }

    return ret;
}
