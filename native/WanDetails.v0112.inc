#include <cmath>
#include <limits>
#include <type_traits>

static NSDictionary *wanObject(id obj) {
    if ([obj isKindOfClass:[NSDictionary class]])
        return obj;

    if ([obj isKindOfClass:[NSString class]]) {
        id parsed = [NSJSONSerialization
            JSONObjectWithData:
                [obj dataUsingEncoding:NSUTF8StringEncoding]
            options:0 error:nullptr];

        if ([parsed isKindOfClass:[NSDictionary class]])
            return parsed;
    }

    return nil;
}

static const char *wanType(id obj) {
    if (!obj) return "missing";
    if (obj == [NSNull null]) return "null";
    if ([obj isKindOfClass:[NSDictionary class]]) return "object";
    if ([obj isKindOfClass:[NSArray class]]) return "array";
    if ([obj isKindOfClass:[NSNumber class]]) return "number";
    if ([obj isKindOfClass:[NSString class]]) return "string";
    return "unknown";
}

static void wanSchema(
    NSDictionary *obj,
    NSArray *keys,
    const char *section
) {
    for (NSString *key in keys) {
        id value = obj[key];
        fprintf(stderr,
            "[SCHEMA] %s.%s: %s",
            section,[key UTF8String],wanType(value));

        if ([value isKindOfClass:[NSArray class]])
            fprintf(stderr," (%lu items)",
                (unsigned long)[value count]);

        fprintf(stderr,"\n");
    }
}

static bool wanNumeric(id obj,double &value) {
    if ([obj isKindOfClass:[NSNumber class]]) {
        value=[obj doubleValue];
        return std::isfinite(value);
    }

    if ([obj isKindOfClass:[NSString class]]) {
        const char *p=[obj UTF8String];
        char *end=nullptr;
        if (!p || !*p) return false;
        value=strtod(p,&end);
        return end!=p && *end==0 && std::isfinite(value);
    }

    return false;
}

template<class T>
static bool wanReadNum(
    NSDictionary *obj,NSString *key,T &out
) {
    double v=0;

    if (!wanNumeric(obj[key],v))
        return false;

    if (v < static_cast<double>(std::numeric_limits<T>::lowest())
        || v > static_cast<double>(std::numeric_limits<T>::max()))
        return false;

    if constexpr (std::is_integral_v<T>) {
        if (std::trunc(v)!=v)
            return false;
    }

    out=static_cast<T>(v);
    return true;
}

static bool wanReadStr(
    NSDictionary *obj,NSString *key,char *&out
) {
    id v=obj[key];
    const char *p="";

    if ([v isKindOfClass:[NSString class]])
        p=[v UTF8String];
    else if ([v isKindOfClass:[NSNumber class]])
        p=[[v stringValue] UTF8String];

    if (!p) return false;

    char *copy=strdup(p);
    if (!copy) return false;

    free(out);
    out=copy;
    return true;
}

extern "C" int fnet_getWanDevProductDetail(
    const char *clientId,
    const char *accessToken,
    const char *devId,
    fnet_dev_product_t **product,
    fnet_dev_detail_t **detail,
    int timeout
) {
    if (product) *product=nullptr;
    if (detail) *detail=nullptr;

    if (!product || !detail ||
        !clientId || !accessToken || !devId ||
        !*devId)
        return FNET_INVALID_PARAMETER;

    @autoreleasepool {
        std::unique_ptr<CURL,decltype(&curl_easy_cleanup)>
            encoder(curl_easy_init(),curl_easy_cleanup);

        if (!encoder)
            return FNET_ERROR;

        char *encoded=curl_easy_escape(
            encoder.get(),devId,0);

        if (!encoded)
            return FNET_ERROR;

        std::string url=
            "https://api.voxelshare.com"
            "/api/v2/external/truck/device/details?id=";

        url+=encoded;
        curl_free(encoded);

        std::string body;
        long status=0;

        auto rc=requestProfile(
            accessToken,timeout,body,status,
            nullptr,url.c_str(),clientId);

        fprintf(stderr,
            "[DETAIL] HTTP %ld; curl %d; bytes %zu\n",
            status,int(rc),body.size());

        if (status==401)
            return FNET_UNAUTHORIZED;

        if (rc!=CURLE_OK || status!=200)
            return FNET_ERROR;

        id root=[NSJSONSerialization
            JSONObjectWithData:[NSData
                dataWithBytes:body.data()
                length:body.size()]
            options:0 error:nullptr];

        NSDictionary *r=wanObject(root);

        if (!r)
            return FNET_ERROR;

        int code=-1;
        if (!wanReadNum(r,@"code",code) || code!=0) {
            fprintf(stderr,"[DETAIL] API code: %d\n",code);
            return FNET_ERROR;
        }

        NSDictionary *data=wanObject(r[@"data"]);

        wanSchema(data,@[@"product",@"detail"],"data");

        NSDictionary *obj=wanObject(data[@"detail"]);

        if (!obj) {
            fprintf(stderr,"[DETAIL] Missing detail object\n");
            return FNET_ERROR;
        }

        wanSchema(obj,@[
            @"deviceID",@"pid",@"nozzleCount",
            @"nozzleStyle",@"status",@"measure",
            @"nozzleModel",@"firmwareVersion",
            @"nozzleTemps",@"nozzleTargetTemps",
            @"platformCurTemperature",
            @"platformTargetTemperature",
            @"chamberTemperature",
            @"chamberTargetTemperature",
            @"progress",@"printLayer",@"targetLayer",
            @"duration",@"estimateTime",
            @"matlStationInfo",@"hasMs",
            @"hlsStream",@"liveFormat"
        ],"detail");

        auto *d=static_cast<fnet_dev_detail_t *>(
            calloc(1,sizeof(fnet_dev_detail_t)));

        auto *p=static_cast<fnet_dev_product_t *>(
            calloc(1,sizeof(fnet_dev_product_t)));

        if (!d || !p) {
            free(d);
            free(p);
            return FNET_ERROR;
        }

        auto fail=[&]() {
            fnet_freeDevDetail(d);
            fnet_freeDevProduct(p);
            return FNET_ERROR;
        };

        #define S(field,key) \
            if (!wanReadStr(obj,@key,d->field)) return fail();

        S(devId,"deviceID")
        S(measure,"measure")
        S(nozzleModel,"nozzleModel")
        S(firmwareVersion,"firmwareVersion")
        S(macAddr,"mac")
        S(ipAddr,"ipAddress")
        S(name,"printerName")
        S(location,"location")
        S(status,"status")
        S(jobId,"jobID")
        S(printFileName,"fileName")
        S(printFileThumbUrl,"thumbnailPath")
        S(rightFilamentType,"rightFilamentType")
        S(leftFilamentType,"LeftFilamentType")
        S(internalFanStatus,"internal")
        S(externalFanStatus,"external")
        S(clearFanStatus,"clearFan")
        S(doorStatus,"door")
        S(lightStatus,"light")
        S(autoShutdown,"delayClose")
        S(errorCode,"errorCode")

        #undef S

        d->cameraStreamUrl=strdup("");
        d->polarRegisterCode=strdup("");
        d->flashRegisterCode=strdup("");
        d->indepMatlInfo.materialName=strdup("");
        d->indepMatlInfo.materialColor=strdup("");

        if (!d->cameraStreamUrl ||
            !d->polarRegisterCode ||
            !d->flashRegisterCode ||
            !d->indepMatlInfo.materialName ||
            !d->indepMatlInfo.materialColor)
            return fail();

        NSDictionary *prod=wanObject(data[@"product"]);

        const char *pidSource="detail";

        if (!wanReadNum(obj,@"pid",d->pid) || d->pid<=0) {
            pidSource="product";

            if (!wanReadNum(prod,@"pid",d->pid) || d->pid<=0) {
                pidSource="data";

                if (!wanReadNum(data,@"pid",d->pid) || d->pid<=0) {
                    pidSource="root";

                    if (!wanReadNum(r,@"pid",d->pid) || d->pid<=0) {
                        d->pid=cachedWanPid(devId);
                        pidSource="device-list model";
                    }
                }
            }
        }


        // Cloud PID is hexadecimal.
        // Confirm against the model from the device list.
        const int expectedPid = cachedWanPid(devId);

        if (d->pid == 29 && expectedPid == 0x0029) {
            d->pid = expectedPid;
            pidSource = "hex PID confirmed by model";
        }

        fprintf(stderr,
            "[MODEL] PID=%d; source=%s\\n",
            d->pid,pidSource);

        wanSchema(prod,@[@"pid",@"model",@"capability"],"product");
        wanSchema(data,@[@"pid",@"model"],"data");

        if (d->pid<=0 ||
            !wanReadNum(obj,@"nozzleCount",d->nozzleCnt) ||
            d->nozzleCnt<1 || d->nozzleCnt>16 ||
            !*d->status || !*d->devId) {

            fprintf(stderr,
                "[DETAIL] Invalid identity fields\n");
            return fail();
        }

        #define N(field,key) \
            wanReadNum(obj,@key,d->field);

        N(nozzleStyle,"nozzleStyle")
        N(printLayer,"printLayer")
        N(targetPrintLayer,"targetLayer")
        N(printProgress,"progress")
        N(rightTemp,"rightTemperature")
        N(leftTemp,"leftTemperature")
        N(rightTargetTemp,"rightTargetTemperature")
        N(leftTargetTemp,"leftTargetTemperature")
        N(platTargetTemp,"platformTargetTemperature")
        N(chamberTemp,"chamberTemperature")
        N(chamberTargetTemp,"chamberTargetTemperature")
        N(fillAmount,"fillingAmount")
        N(zAxisCompensation,"zAxisCompensation")
        N(currentPrintSpeed,"currentSpeed")
        N(printSpeedAdjust,"entiretySpeed")
        N(printDuration,"duration")
        N(estimatedTime,"estimateTime")
        N(estimatedRightLen,"estimateLengthRight")
        N(estimatedLeftLen,"estimateLengthLeft")
        N(coolingFanSpeed,"coolingFan")
        N(coolingFanLeftSpeed,"coolingLeftFan")
        N(chamberFanSpeed,"chamberFan")
        N(hasRightFilament,"hasRightFilament")
        N(hasLeftFilament,"hasLeftFilement")
        N(hasMatlStation,"hasMs")
        N(autoShutdownTime,"delayTime")
        N(tvoc,"tvoc")
        N(remainingDiskSpace,"remainMemory")
        N(cumulativePrintTime,"cumulativePrintTime")
        N(cumulativeFilament,"cumulativeFilament")

        #undef N

        if (!wanReadNum(
                obj,@"platformCurTemperature",d->platTemp)
            || d->printProgress<0
            || d->printProgress>1) {

            fprintf(stderr,
                "[DETAIL] Invalid platform/progress data\n");
            return fail();
        }

        NSArray *temps=obj[@"nozzleTemps"];
        NSArray *targets=obj[@"nozzleTargetTemps"];

        if (![temps isKindOfClass:[NSArray class]] ||
            ![targets isKindOfClass:[NSArray class]] ||
            [temps count]!=d->nozzleCnt ||
            [targets count]!=d->nozzleCnt) {

            fprintf(stderr,
                "[DETAIL] Unexpected temperature arrays\n");
            return fail();
        }

        d->nozzleTemps=static_cast<double *>(
            calloc(d->nozzleCnt,sizeof(double)));

        d->nozzleTargetTemps=static_cast<double *>(
            calloc(d->nozzleCnt,sizeof(double)));

        if (!d->nozzleTemps || !d->nozzleTargetTemps)
            return fail();

        for (int i=0;i<d->nozzleCnt;i++) {
            if (!wanNumeric(temps[i],d->nozzleTemps[i])
                || !wanNumeric(
                    targets[i],d->nozzleTargetTemps[i]))
                return fail();
        }

        NSDictionary *ms=wanObject(
            obj[@"matlStationInfo"]);

        if (ms) {
            wanSchema(ms,@[
                @"slotCnt",@"currentSlot",
                @"currentLoadSlot",@"stateAction",
                @"stateStep",@"slotInfos"
            ],"materials");

            NSArray *slots=ms[@"slotInfos"];

            if ([slots isKindOfClass:[NSArray class]]
                && [slots count]<=32) {

                d->hasMatlStation=1;
                d->matlStationInfo.slotCnt=int([slots count]);

                wanReadNum(ms,@"currentSlot",
                    d->matlStationInfo.currentSlot);

                wanReadNum(ms,@"currentLoadSlot",
                    d->matlStationInfo.currentLoadSlot);

                wanReadNum(ms,@"stateAction",
                    d->matlStationInfo.stateAction);

                wanReadNum(ms,@"stateStep",
                    d->matlStationInfo.stateStep);

                if ([slots count]>0) {
                    d->matlStationInfo.slotInfos=
                        static_cast<fnet_matl_slot_info_t *>(
                            calloc([slots count],
                            sizeof(fnet_matl_slot_info_t)));

                    if (!d->matlStationInfo.slotInfos)
                        return fail();
                }

                for (int i=0;i<[slots count];i++) {
                    NSDictionary *slot=wanObject(slots[i]);

                    if (!slot) return fail();

                    auto &dst=d->matlStationInfo.slotInfos[i];

                    if (!wanReadNum(slot,@"slotId",dst.slotId)
                        || !wanReadStr(slot,@"materialName",
                            dst.materialName)
                        || !wanReadStr(slot,@"materialColor",
                            dst.materialColor))
                        return fail();

                    wanReadNum(slot,@"hasFilament",
                        dst.hasFilament);
                }
            }
        }

        // Initial read-only cloud implementation.
        // Control capabilities remain disabled.
        d->camera=2;
        d->moveCtrl=2;
        d->extrudeCtrl=2;

        *product=p;
        *detail=d;

        fprintf(stderr,
            "[DETAIL] REAL DEVICE PASSED; PID=%d; nozzles=%d\n",
            d->pid,d->nozzleCnt);

        fprintf(stderr,
            "[DETAIL] Bed %.1f C; progress %.1f%%; layers %d/%d\n",
            d->platTemp,d->printProgress*100,
            d->printLayer,d->targetPrintLayer);

        return FNET_OK;
    }
}
