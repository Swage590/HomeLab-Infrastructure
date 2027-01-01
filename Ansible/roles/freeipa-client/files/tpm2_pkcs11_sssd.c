/*
 * Minimal PKCS#11 proxy wrapper for tpm2-pkcs11 so SSSD's p11_child accepts
 * embedded TPM 2.0 tokens (SSSD p11_child_openssl.c skips slots lacking
 * CKF_REMOVABLE_DEVICE, while tpm2-pkcs11 sets only CKF_TOKEN_PRESENT |
 * CKF_HW_SLOT). Enabled strictly for `p11_child` via p11-kit config.
 *
 * Performs zero cryptographic modifications: delegates every PKCS#11 call
 * verbatim to /usr/lib/pkcs11/libtpm2_pkcs11.so and ORs CKF_REMOVABLE_DEVICE
 * on C_GetSlotInfo when CKF_TOKEN_PRESENT is set.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stddef.h>
#include <string.h>
#include <p11-kit-1/p11-kit/pkcs11.h>

static void *real_handle = NULL;
static CK_FUNCTION_LIST_PTR real_fl = NULL;
static CK_FUNCTION_LIST wrapped_fl;

static CK_RV wrapped_C_GetSlotInfo(CK_SLOT_ID slotID, CK_SLOT_INFO_PTR pInfo) {
    CK_RV rv = real_fl->C_GetSlotInfo(slotID, pInfo);
    if (rv == CKR_OK && pInfo != NULL && (pInfo->flags & CKF_TOKEN_PRESENT)) {
        pInfo->flags |= CKF_REMOVABLE_DEVICE;
    }
    return rv;
}

__attribute__((visibility("default")))
CK_RV C_GetFunctionList(CK_FUNCTION_LIST_PTR_PTR ppFunctionList) {
    if (ppFunctionList == NULL) {
        return CKR_ARGUMENTS_BAD;
    }
    if (real_fl == NULL) {
        real_handle = dlopen("/usr/lib/pkcs11/libtpm2_pkcs11.so", RTLD_NOW | RTLD_LOCAL);
        if (real_handle == NULL) {
            return CKR_GENERAL_ERROR;
        }
        CK_C_GetFunctionList real_get_fl =
            (CK_C_GetFunctionList)dlsym(real_handle, "C_GetFunctionList");
        if (real_get_fl == NULL) {
            return CKR_GENERAL_ERROR;
        }
        CK_RV rv = real_get_fl(&real_fl);
        if (rv != CKR_OK || real_fl == NULL) {
            return rv != CKR_OK ? rv : CKR_GENERAL_ERROR;
        }
        memcpy(&wrapped_fl, real_fl, sizeof(CK_FUNCTION_LIST));
        wrapped_fl.C_GetSlotInfo = wrapped_C_GetSlotInfo;
    }
    *ppFunctionList = &wrapped_fl;
    return CKR_OK;
}
