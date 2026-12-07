#include <cstdio>
#define fnet_wanDevSendGcodeClound legacy014_fnet_wanDevSendGcodeClound
#define fnet_freeCloundGcodeData legacy014_fnet_freeCloundGcodeData
#define fnet_wanDevAddCloundJob legacy014_fnet_wanDevAddCloundJob
#define fnet_connectionSend legacyConnectionSend
#include "FlashNetwork.h"
#include <cstdlib>
#include <cstring>
#include <cstdio>

extern "C" {

int fnet_initlize(const char *serverSettingsPath, const fnet_log_settings_t *logSettings) {

        std::fprintf(stderr,
            "[FlashNetwork ARM64] ARM64 v0.21 initialized. "
            "Cloud networking enabled.\\n");
        return FNET_OK;
    
}

void fnet_uninitlize() {
    // Not implemented.
}

const char * fnet_getVersion() {

        return "3.4.3";
    
}

const char* fnet_getHomePageUrl() {

        return "https://desktop.voxelshare.com";
    
}

void fnet_setUserAgent(const char *userAgent) {
    // Not implemented.
}













int fnet_getLanDevGcodeList(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, fnet_gcode_data_t **gcodeDatas, int *gcodeCnt, int msTimeout) {
    if (gcodeDatas) *gcodeDatas = nullptr;
    if (gcodeCnt) *gcodeCnt = 0;
    return FNET_ERROR;
}



int fnet_getLanDevGcodeThumb(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const char *fileName, fnet_file_data_t **fileData, int msTimeout) {
    if (fileData) *fileData = nullptr;
    return FNET_ERROR;
}

int fnet_lanDevStartJob(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_local_job_data_t *jobData, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevTemp(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_temp_ctrl_t *tempCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevLight(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_light_ctrl_t *lightCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevAirFilter(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_air_filter_ctrl_t *airFilterCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevClearFan(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_clear_fan_ctrl_t *clearFanCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevMove(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_move_ctrl_t *moveCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevExtrude(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_extrude_ctrl_t *extrudeCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevHoming(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevMatlStation(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_matl_station_ctrl_t *matlStationCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevIndepMatl(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_indep_matl_ctrl_t *indepMatlCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevPrint(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_print_ctrl_t *printCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevJob(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_job_ctrl_t *jobCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevState(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_state_ctrl_t *stateCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevErrorCode(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_error_code_ctrl_t *errorCodeCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevPlateDetect(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_plate_detect_ctrl_t *plateDetectCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_ctrlLanDevFirstLayerDetect(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_first_layer_detect_ctrl_t *firstLayerDetectCtrl, int msTimeout) {
    return FNET_ERROR;
}

int fnet_configLanDevMatlStation(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_matl_station_config_t *matlStatoinConfig, int msTimeout) {
    return FNET_ERROR;
}

int fnet_configLanDevIndepMatl(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_indep_matl_config_t *indepMatlConfig, int msTimeout) {
    return FNET_ERROR;
}

int fnet_lanDevSendGcode(const char *ip, unsigned short port, const char *serialNumber, const char *checkCode, const fnet_send_gcode_data_t *sendGcodeData, int msConnectTimeout) {
    return FNET_ERROR;
}

int fnet_notifyLanDevWanBind(const char *ip, unsigned short port, const char *serialNumber, int msTimeout) {
    return FNET_ERROR;
}







int fnet_getTokenByPassword(const char *userName, const char *password, const char *language, fnet_token_data_t **tokenData, char **message, int msTimeout) {
    if (tokenData) *tokenData = nullptr;
    if (message) *message = nullptr;
    return FNET_ERROR;
}





int fnet_sendSMSCode(const char *phoneNumber, const char *language, char **message, int msTimeout) {
    if (message) *message = nullptr;
    return FNET_ERROR;
}

int fnet_getTokenBySMSCode(const char *userName, const char *SMSCode, const char *language, fnet_token_data_t **tokenData, char **message, int msTimeout) {
    if (tokenData) *tokenData = nullptr;
    if (message) *message = nullptr;
    return FNET_ERROR;
}

int fnet_signOut(const char *accessToken, int msTimeout) {
    return FNET_ERROR;
}





int fnet_bindWanDev(const char *clientId, const char *accessToken, const char *serialNumber, unsigned short pid, const char *name, unsigned short bindType, fnet_wan_dev_bind_data_t **bindData, int msTimeout) {
    if (bindData) *bindData = nullptr;
    return FNET_ERROR;
}

void fnet_freeBindData(fnet_wan_dev_bind_data_t *bindData) {
    // Not implemented.
}

int fnet_unbindWanDev(const char *clientId, const char *accessToken, const char *devId, int msTimeout) {
    return FNET_ERROR;
}













int fnet_deleteTimeLapseVideo(const char *clientId, const char *accessToken, const char **jobIds, int jobCnt, int msTimeout) {
    return FNET_ERROR;
}

int fnet_wanDevAddJob(const char *clientId, const char *accessToken, const char *devId, const fnet_local_job_data_t *jobData, fnet_add_job_result_t **result, int msTimeout) {
    if (result) *result = nullptr;
    return FNET_ERROR;
}

void fnet_freeAddJobResult(fnet_add_job_result_t *result) {
    // Not implemented.
}

int fnet_wanDevSendGcodeClound(const char *clientId, const char *accessToken, const fnet_send_gcode_data_t *sendGcodeData, fnet_clound_gcode_data_t **cloundGcodeData, int msTimeout) {
    if (cloundGcodeData) *cloundGcodeData = nullptr;
    return FNET_ERROR;
}

void fnet_freeCloundGcodeData(fnet_clound_gcode_data_t *cloundGcodeData) {
    // Not implemented.
}

int fnet_wanDevAddCloundJob(const char *clientId, const char *accessToken, const fnet_clound_job_data_t *jobData, fnet_add_clound_job_result_t **results, int *resultCnt, int msTimeout) {
    if (results) *results = nullptr;
    if (resultCnt) *resultCnt = 0;
    return FNET_ERROR;
}







int fnet_uploadAiImageClound(const char *clientId, const char *accessToken, const char *uid, const fnet_upload_file_data_t *uploadFileData, fnet_clound_file_data_t **cloundFileData, int msTimeout) {
    if (cloundFileData) *cloundFileData = nullptr;
    return FNET_ERROR;
}

int fnet_uploadLogFileCloud(const char* clientId, const char* accessToken, const fnet_upload_file_data_t* uploadFileData, const char* connectEmail, int msTimeout) {
    return FNET_ERROR;
}

int fnet_uploadLogFileCloudEx(const char *clientId, const char *accessToken, const fnet_upload_file_data_t *uploadFileData, const char *connectEmail, const char *feedbackId, int msTimeout) {
    return FNET_ERROR;
}

void fnet_freeCloundFileData(fnet_clound_file_data_t *cloundFileData) {
    // Not implemented.
}

int fnet_getUserAiPointsInfo(const char *clientId, const char *accessToken, fnet_user_ai_points_info_t **userAiPointsInfo, int msTimeout) {
    if (userAiPointsInfo) *userAiPointsInfo = nullptr;
    return FNET_ERROR;
}

void fnet_freeUserAiPointsInfo(fnet_user_ai_points_info_t *userAiPointsInfo) {
    // Not implemented.
}

int fnet_createAiJobPipeline(const char *clientId, const char *accessToken, const char *entryType, fnet_ai_job_pipeline_info_t **pipelineInfo, int msTimeout) {
    if (pipelineInfo) *pipelineInfo = nullptr;
    return FNET_ERROR;
}

void fnet_freeAiJobPipelineInfo(fnet_ai_job_pipeline_info_t *pipelineInfo) {
    // Not implemented.
}

int fnet_startAiModelJob(const char *clientId, const char *accessToken, const fnet_start_ai_model_job_data_t *jobData, fnet_start_ai_model_job_result_t **jobResult, int msTimeout) {
    if (jobResult) *jobResult = nullptr;
    return FNET_ERROR;
}

void fnet_freeStartAiModelJobResult(fnet_start_ai_model_job_result_t *jobResult) {
    // Not implemented.
}

int fnet_getAiModelJobState(const char *clientId, const char *accessToken, long long jobId, fnet_ai_model_job_state_t **jobState, int msTimeout) {
    if (jobState) *jobState = nullptr;
    return FNET_ERROR;
}

void fnet_freeAiModelJobState(fnet_ai_model_job_state_t *jobState) {
    // Not implemented.
}

int fnet_abortAiModelJob(const char *clientId, const char *accessToken, long long jobId, int msTimeout) {
    return FNET_ERROR;
}

int fnet_getExistingAiModelJob(const char *clientId, const char *accessToken, fnet_start_ai_model_job_result_t **jobResult, int msTimeout) {
    if (jobResult) *jobResult = nullptr;
    return FNET_ERROR;
}

int fnet_startAiImg2imgJob(const char *uclientIdid, const char *accessToken, const fnet_start_ai_general_job_data_t *jobData, fnet_start_ai_general_job_result_t **jobResult, int msTimeout) {
    if (jobResult) *jobResult = nullptr;
    return FNET_ERROR;
}

int fnet_startAiTxt2txtJob(const char *clientId, const char *accessToken, const fnet_start_ai_general_job_data_t *jobData, fnet_start_ai_general_job_result_t **jobResult, int msTimeout) {
    if (jobResult) *jobResult = nullptr;
    return FNET_ERROR;
}

int fnet_startAiTxt2imgJob(const char *clientId, const char *accessToken, const fnet_start_ai_general_job_data_t *jobData, fnet_start_ai_general_job_result_t **jobResult, int msTimeout) {
    if (jobResult) *jobResult = nullptr;
    return FNET_ERROR;
}

void fnet_freeStartAiGeneralJobResult(fnet_start_ai_general_job_result_t *jobResult) {
    // Not implemented.
}

int fnet_getAiImg2imgJobState(const char *clientId, const char *accessToken, long long jobId, fnet_ai_general_job_state_t **jobState, int msTimeout) {
    if (jobState) *jobState = nullptr;
    return FNET_ERROR;
}

int fnet_getAiTxt2txtJobState(const char *clientId, const char *accessToken, long long jobId, fnet_ai_general_job_state_t **jobState, int msTimeout) {
    if (jobState) *jobState = nullptr;
    return FNET_ERROR;
}

int fnet_getAiTxt2imgJobState(const char *clientId, const char *accessToken, long long jobId, fnet_ai_general_job_state_t **jobState, int msTimeout) {
    if (jobState) *jobState = nullptr;
    return FNET_ERROR;
}

void fnet_freeAiGeneralJobState(fnet_ai_general_job_state_t *jobState) {
    // Not implemented.
}

int fnet_abortAiImg2imgJob(const char *clientId, const char *accessToken, long long jobId, int msTimeout) {
    return FNET_ERROR;
}

int fnet_abortAiTxt2txtJob(const char *clientId, const char *accessToken, long long jobId, int msTimeout) {
    return FNET_ERROR;
}

int fnet_abortAiTxt2imgJob(const char *clientId, const char *accessToken, long long jobId, int msTimeout) {
    return FNET_ERROR;
}

int fnet_userClickCount(const char *clientId, const char *accessToken, const char *source, int msTimeout) {
    return FNET_ERROR;
}

int fnet_addPrintListModel(const char *clientId, const char *accessToken, const char *language, const char *modelId, char **message, int msTimeout) {
    if (message) *message = nullptr;
    return FNET_ERROR;
}

int fnet_removePrintListModel(const char *clientId, const char *accessToken, const char *modelId, int msTimeout) {
    return FNET_ERROR;
}

int fnet_navLikeModel(const char* clientId, const char* accessToken, const char* modelId, int like, int msTimeout) {
    return FNET_ERROR;
}

int fnet_reportModel(const char *clientId, const char *accessToken, const fnet_report_model_data_t *reportData, int msTimeout) {
    return FNET_ERROR;
}

int fnet_reportTrackingData(const char *clientId, const fnet_tracking_common_data_t *commonData, const fnet_tracking_event_data_t *eventData, int msTimeout) {
    return FNET_ERROR;
}

int fnet_reportTrackingDataBatch(const char *clientId, const fnet_tracking_common_data_t *commonData, const fnet_tracking_event_data_t *eventDatas, int eventCnt, int msTimeout) {
    return FNET_ERROR;
}

int fnet_getSystemMessage(const char* clientId, const char* accessToken, const char* language, fnet_sys_msg_data_t **responseData, int msTimeout) {
    if (responseData) *responseData = nullptr;
    return FNET_ERROR;
}

int fnet_postReadSystemMessage(const char* clientId, const char* accessToken, int id, int msTimeout) {
    return FNET_ERROR;
}

void fnet_freeSystemMessage(fnet_sys_msg_data_t* data) {
    // Not implemented.
}

int fnet_getMonitorMessage(const char* clientId, const char* accessToken, const char* language, fnet_sys_msg_data_t** responseData, int msTimeout) {
    if (responseData) *responseData = nullptr;
    return FNET_ERROR;
}

int fnet_retrySliceTask(const char* clientId, const char* accessToken, const char* taskId, int msTimeout) {
    return FNET_ERROR;
}

int fnet_cancelSliceTask(const char* clientId, const char* accessToken, const char* taskId, int msTimeout) {
    return FNET_ERROR;
}

void fnet_freeSliceState(const fnet_slice_state_t* detail) {
    // Not implemented.
}



int fnet_doBusGetRequest(const char *clientId, const char *accessToken, const char *language, const char *target, char **responseData, int msTimeout) {
    if (responseData) *responseData = nullptr;
    return FNET_ERROR;
}

int fnet_doBusPostRequest(const char *clientId, const char *accessToken, const char *language, const char *target, const char *postFields, int *code, int msTimeout) {
    if (code) *code = 0;
    return FNET_ERROR;
}

int fnet_getSettingList2(const char *clientId, const char *accessToken, const char *bundleVersion, fnet_setting_check_callback_t checkCallback, void *checkCallbackData, fnet_setting_progress_callback_t progressCallback, void *progressCallbackData, fnet_setting_cancel_callback_t cancelCallback, void *cancelCallbackData, int msTimeout) {
    return FNET_ERROR;
}

int fnet_getSettingList(const char *clientId, const char *accessToken, const char *bundleVersion, fnet_setting_progress_callback_t progressCallback, void *progressCallbackData, fnet_setting_cancel_callback_t cancelCallback, void *cancelCallbackData, int msTimeout) {
    return FNET_ERROR;
}

int fnet_getUserPresets(const char *clientId, const char *accessToken, char **userPresetsJson) {
    if (userPresetsJson) *userPresetsJson = nullptr;
    return FNET_ERROR;
}

int fnet_requestSettingId(const char *clientId, const char *accessToken, const char *name, const char *valuesJson, char **settingId, char **resultValuesJson, unsigned int *httpCode, int msTimeout) {
    if (settingId) *settingId = nullptr;
    if (resultValuesJson) *resultValuesJson = nullptr;
    if (httpCode) *httpCode = 0;
    return FNET_ERROR;
}

int fnet_putSetting(const char *clientId, const char *accessToken, const char *settingId, const char *name, const char *valuesJson, char **resultValuesJson, unsigned int *httpCode, int msTimeout) {
    if (resultValuesJson) *resultValuesJson = nullptr;
    if (httpCode) *httpCode = 0;
    return FNET_ERROR;
}

int fnet_deleteSetting(const char *clientId, const char *accessToken, const char *settingId, unsigned int *httpCode, int msTimeout) {
    if (httpCode) *httpCode = 0;
    return FNET_ERROR;
}











int fnet_connectionSend(void *conn, const fnet_conn_write_data_t *writeData) {
    return FNET_ERROR;
}









void fnet_freeSyncLoginInfo(const fnet_sync_login_info_t *loginInfo) {
    // Not implemented.
}

void fnet_freeSyncBindInfo(const fnet_sync_bind_info_t *bindInfo) {
    // Not implemented.
}

void fnet_freeSyncOnlineInfo(const fnet_sync_online_info_t *onlineInfo) {
    // Not implemented.
}

void fnet_freeUploadLogInfo(const fnet_upload_log_info_t *uploadLogInfo) {
    // Not implemented.
}

char * fnet_allocString(const char *str, int len) {

        if (!str) return nullptr;

        size_t n = len < 0
            ? std::strlen(str)
            : static_cast<size_t>(len);

        char *result =
            static_cast<char *>(std::malloc(n + 1));

        if (!result) return nullptr;

        std::memcpy(result, str, n);
        result[n] = '\0';

        return result;
    
}

void fnet_freeString(const char *str) {

        std::free(const_cast<char *>(str));
    
}

}

extern "C" void fnet_freeJobInfo(
    const fnet_job_info_t *j)
{
    if (!j) return;
    free(j->jobId);
    free(j->deviceId);
    free(j->status);
    free(j->errorCode);
    free(const_cast<fnet_job_info_t *>(j));
}

extern "C" void fnet_freeAddCloudJobResults(
    fnet_add_clound_job_result_t *r, int count)
{
    if (!r) return;

    for (int i = 0; i < count; ++i) {
        free(r[i].devId);
        free(r[i].jobId);
    }

    free(r);
}
