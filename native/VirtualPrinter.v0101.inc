#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <chrono>
#include <algorithm>

static constexpr unsigned short VirtualPID = 0x0029;
static constexpr unsigned short VirtualPort = 18888;
static const char *VirtualSN = "VIRTUAL-C5P-001";

static bool virtualEnabled() {
    const char *v = getenv("FLASHNETWORK_VIRTUAL");
    return v && strcmp(v,"1")==0;
}

static bool virtualTarget(
    const char *ip,
    unsigned short port,
    const char *sn
) {
    return virtualEnabled()
        && ip && strcmp(ip,"127.0.0.1")==0
        && port==VirtualPort
        && sn && strcmp(sn,VirtualSN)==0;
}

extern "C" int fnet_getLanDevList(
    fnet_lan_dev_info_t **infos,
    int *count,
    int timeout
) {
    if (!infos || !count)
        return FNET_INVALID_PARAMETER;

    *infos=nullptr;
    *count=0;

    if (!virtualEnabled())
        return FNET_ERROR;

    auto *d=static_cast<fnet_lan_dev_info_t *>(
        calloc(1,sizeof(fnet_lan_dev_info_t)));

    if (!d) return FNET_ERROR;

    snprintf(d->serialNumber,sizeof(d->serialNumber),
        "%s",VirtualSN);

    snprintf(d->name,sizeof(d->name),
        "Creator 5 Pro - Virtual");

    snprintf(d->ip,sizeof(d->ip),"127.0.0.1");

    d->port=VirtualPort;
    d->pid=VirtualPID;
    d->vid=0;
    d->connectMode=0;
    d->bindStatus=0;
    d->bindType=0;

    *infos=d;
    *count=1;

    fprintf(stderr,
        "[VIRTUAL] Creator 5 Pro discovered\n");

    return FNET_OK;
}

extern "C" void fnet_freeLanDevInfos(
    fnet_lan_dev_info_t *infos
) {
    free(infos);
}

extern "C" int fnet_getLanDevProduct(
    const char *ip,
    unsigned short port,
    const char *sn,
    const char *checkCode,
    fnet_dev_product_t **out,
    int timeout
) {
    if (!out) return FNET_INVALID_PARAMETER;
    *out=nullptr;

    if (!virtualTarget(ip,port,sn))
        return FNET_ERROR;

    auto *p=static_cast<fnet_dev_product_t *>(
        calloc(1,sizeof(fnet_dev_product_t)));

    if (!p) return FNET_ERROR;

    p->nozzleTempCtrlState=0;
    p->platformTempCtrlState=0;
    p->chamberTempCtrlState=0;
    p->lightCtrlState=0;
    p->internalFanCtrlState=0;
    p->externalFanCtrlState=0;

    *out=p;

    fprintf(stderr,
        "[VIRTUAL] Product information requested\n");

    return FNET_OK;
}

extern "C" void fnet_freeDevProduct(
    fnet_dev_product_t *p
) {
    free(p);
}

#define VIRTUAL_STRING_FIELDS(X) \
    X(devId) \
    X(measure) \
    X(nozzleModel) \
    X(firmwareVersion) \
    X(macAddr) \
    X(ipAddr) \
    X(name) \
    X(location) \
    X(status) \
    X(jobId) \
    X(printFileName) \
    X(printFileThumbUrl) \
    X(rightFilamentType) \
    X(leftFilamentType) \
    X(internalFanStatus) \
    X(externalFanStatus) \
    X(clearFanStatus) \
    X(doorStatus) \
    X(lightStatus) \
    X(autoShutdown) \
    X(cameraStreamUrl) \
    X(polarRegisterCode) \
    X(flashRegisterCode) \
    X(errorCode) \
    X(indepMatlInfo.materialName) \
    X(indepMatlInfo.materialColor)

extern "C" void fnet_freeDevDetail(
    const fnet_dev_detail_t *d
) {
    if (!d) return;

    #define FREE_FIELD(name) free(d->name);
    VIRTUAL_STRING_FIELDS(FREE_FIELD)
    #undef FREE_FIELD

    free(d->nozzleTemps);
    free(d->nozzleTargetTemps);

    if (d->matlStationInfo.slotInfos) {
        for (int i=0;i<d->matlStationInfo.slotCnt;i++) {
            free(d->matlStationInfo.slotInfos[i].materialName);
            free(d->matlStationInfo.slotInfos[i].materialColor);
        }
        free(d->matlStationInfo.slotInfos);
    }

    free(const_cast<fnet_dev_detail_t *>(d));
}

extern "C" int fnet_getLanDevDetail(
    const char *ip,
    unsigned short port,
    const char *sn,
    const char *checkCode,
    fnet_dev_detail_t **out,
    int timeout
) {
    if (!out) return FNET_INVALID_PARAMETER;
    *out=nullptr;

    if (!virtualTarget(ip,port,sn))
        return FNET_ERROR;

    auto *d=static_cast<fnet_dev_detail_t *>(
        calloc(1,sizeof(fnet_dev_detail_t)));

    if (!d) return FNET_ERROR;

    #define INIT_FIELD(name) \
        d->name=strdup(""); \
        if (!d->name) { \
            fnet_freeDevDetail(d); \
            return FNET_ERROR; \
        }

    VIRTUAL_STRING_FIELDS(INIT_FIELD)
    #undef INIT_FIELD

    auto assign=[](char *&field,const char *value) {
        char *p=strdup(value);
        if (!p) return false;
        free(field);
        field=p;
        return true;
    };

    if (!assign(d->devId,VirtualSN)
        || !assign(d->name,"Creator 5 Pro - Virtual")
        || !assign(d->ipAddr,"127.0.0.1")
        || !assign(d->macAddr,"02:00:00:00:00:01")
        || !assign(d->status,"ready")
        || !assign(d->location,"Local simulator")
        || !assign(d->firmwareVersion,"0.0.1")
        || !assign(d->nozzleModel,"0.4")
        || !assign(d->rightFilamentType,"PLA")
        || !assign(d->leftFilamentType,"PLA")
        || !assign(d->internalFanStatus,"close")
        || !assign(d->externalFanStatus,"close")
        || !assign(d->clearFanStatus,"close")
        || !assign(d->doorStatus,"close")
        || !assign(d->lightStatus,"open")
        || !assign(d->autoShutdown,"close")
    ) {
        fnet_freeDevDetail(d);
        return FNET_ERROR;
    }

    d->pid=VirtualPID;
    d->nozzleCnt=4;
    d->nozzleStyle=0;

    d->nozzleTemps=static_cast<double *>(
        calloc(4,sizeof(double)));

    d->nozzleTargetTemps=static_cast<double *>(
        calloc(4,sizeof(double)));

    if (!d->nozzleTemps || !d->nozzleTargetTemps) {
        fnet_freeDevDetail(d);
        return FNET_ERROR;
    }

    for (int i=0;i<4;i++) {
        d->nozzleTemps[i]=25.0;
        d->nozzleTargetTemps[i]=0.0;
    }

    d->rightTemp=25.0;
    d->leftTemp=25.0;
    d->platTemp=26.0;
    d->chamberTemp=24.0;
    d->printProgress=0;
    d->printSpeedAdjust=100;
    d->remainingDiskSpace=16;
    d->hasRightFilament=1;
    d->hasLeftFilament=1;
    d->camera=2;
    d->moveCtrl=2;
    d->extrudeCtrl=2;
    d->lidar=0;


    // Four simulated filament slots.
    const char *colors[4] = {
        "#E53935", "#1976D2", "#FFFFFF", "#222222"
    };

    d->hasMatlStation=1;
    d->matlStationInfo.slotCnt=4;
    d->matlStationInfo.currentSlot=0;
    d->matlStationInfo.currentLoadSlot=0;

    d->matlStationInfo.slotInfos =
        static_cast<fnet_matl_slot_info_t *>(
            calloc(4,sizeof(fnet_matl_slot_info_t)));

    if (!d->matlStationInfo.slotInfos) {
        fnet_freeDevDetail(d);
        return FNET_ERROR;
    }

    for (int i=0;i<4;i++) {
        auto &slot=d->matlStationInfo.slotInfos[i];
        slot.slotId=i;
        slot.hasFilament=1;
        slot.materialName=strdup("PLA");
        slot.materialColor=strdup(colors[i]);

        if (!slot.materialName || !slot.materialColor) {
            fnet_freeDevDetail(d);
            return FNET_ERROR;
        }
    }

    // Local demo cycle: no hardware commands.
    const char *demo=getenv("FLASHNETWORK_DEMO");

    if (demo && strcmp(demo,"1")==0) {

        using Clock=std::chrono::steady_clock;
        static const auto started=Clock::now();

        double t=std::chrono::duration<double>(
            Clock::now()-started).count();

        double heat=std::clamp(t/30.0,0.0,1.0);
        double progress=std::clamp(
            (t-30.0)/120.0,0.0,1.0);

        bool completed=t>=150.0;

        const char *state =
            completed ? "completed" :
            t<30.0 ? "heating" : "printing";

        if (!assign(d->status,state)
            || !assign(d->jobId,"VIRTUAL-DEMO-001")
            || !assign(d->printFileName,"Demo Cube.gcode")
        ) {
            fnet_freeDevDetail(d);
            return FNET_ERROR;
        }

        double cooling=completed ?
            std::clamp((t-150.0)/60.0,0.0,1.0) : 0.0;

        for (int i=0;i<4;i++) {
            d->nozzleTemps[i]=
                25.0+195.0*heat*(1.0-cooling);

            d->nozzleTargetTemps[i]=
                completed ? 0.0 : 220.0;
        }

        d->rightTemp=d->nozzleTemps[0];
        d->leftTemp=d->nozzleTemps[1];

        d->rightTargetTemp=completed ? 0.0 : 220.0;
        d->leftTargetTemp=completed ? 0.0 : 220.0;

        d->platTemp=26.0+34.0*heat*(1.0-cooling);
        d->platTargetTemp=completed ? 0.0 : 60.0;
        d->chamberTemp=24.0+8.0*heat*(1.0-cooling);

        d->printProgress=progress;
        d->targetPrintLayer=200;
        d->printLayer=int(200*progress);
        d->printDuration=std::min(t,150.0);
        d->estimatedTime=150.0;
        d->currentPrintSpeed=
            t>=30.0 && !completed ? 180.0 : 0.0;

        d->coolingFanSpeed=
            t>=30.0 && !completed ? 100.0 : 0.0;

        d->matlStationInfo.stateAction=
            t>=30.0 && !completed ? 4 : 0;

        fprintf(stderr,
            "[DEMO] %s; progress %.1f%%; layer %d/200\n",
            state,progress*100.0,d->printLayer);
    }

    *out=d;

    fprintf(stderr,
        "[VIRTUAL] Telemetry requested; nozzles: 4\n");

    return FNET_OK;
}

#undef VIRTUAL_STRING_FIELDS
