//! C interface to scrap_core::verify_execution_grant.
use super::ScrapErrorCode;
use scrap_core::{
    grant::MAX_GRANT_BYTES, verify_execution_grant, GrantContext, ScrapError, VerifiedGrant,
};
use std::{
    ffi::{c_char, CStr},
    ptr, slice,
};

#[repr(C)]
pub struct ScrapGrantContext {
    pub issuer: *const c_char,
    pub issuer_key: *const u8,
    pub issuer_key_len: usize,
    pub audience: *const c_char,
    pub operation: *const c_char,
    pub now: u64,
}

/// Borrowed UTF-8. The verified handle owns this storage.
#[repr(C)]
#[derive(Default)]
pub struct ScrapTextView {
    pub data: *const u8,
    pub len: usize,
}

impl From<&str> for ScrapTextView {
    fn from(s: &str) -> Self {
        Self {
            data: s.as_ptr(),
            len: s.len(),
        }
    }
}

#[repr(C)]
#[derive(Default)]
pub struct ScrapGrantClaims {
    pub issuer: ScrapTextView,
    pub audience: ScrapTextView,
    pub subject: ScrapTextView,
    pub operation: ScrapTextView,
    pub jti: ScrapTextView,
    pub commander_key: *const u8,
    pub valid_from: u64,
    pub deadline: u64,
}

fn error_code(e: ScrapError) -> i32 {
    (match e {
        ScrapError::ConstraintViolation(_) | ScrapError::MissingField(_) => {
            ScrapErrorCode::AuthorizationDenied
        }
        other => ScrapErrorCode::from(other),
    }) as i32
}

/// # Safety
/// Non-null input pointers must be readable for the specified lengths. Context
/// strings must be NUL-terminated. The output slot must be writable and distinct
/// from the inputs. See scrap.h for ownership.
#[no_mangle]
pub unsafe extern "C" fn scrap_verify_execution_grant(
    bytes: *const u8,
    len: usize,
    context: *const ScrapGrantContext,
    out: *mut *mut VerifiedGrant,
) -> i32 {
    if out.is_null() {
        return ScrapErrorCode::NullPointer as i32;
    }
    unsafe { out.write(ptr::null_mut()) };
    let Some(c) = (unsafe { context.as_ref() }) else {
        return ScrapErrorCode::NullPointer as i32;
    };
    if bytes.is_null()
        || c.issuer_key.is_null()
        || c.issuer.is_null()
        || c.audience.is_null()
        || c.operation.is_null()
    {
        return ScrapErrorCode::NullPointer as i32;
    }
    if c.issuer_key_len != 33 {
        return ScrapErrorCode::InvalidKey as i32;
    }
    if len > MAX_GRANT_BYTES {
        return ScrapErrorCode::CborDecode as i32;
    }
    let strings =
        unsafe { [c.issuer, c.audience, c.operation].map(|p| CStr::from_ptr(p).to_str()) };
    let [Ok(issuer), Ok(audience), Ok(operation)] = strings else {
        return ScrapErrorCode::AuthorizationDenied as i32;
    };
    let ctx = GrantContext {
        issuer,
        audience,
        operation,
        now: c.now,
        issuer_key: unsafe { &*c.issuer_key.cast::<[u8; 33]>() },
    };
    match verify_execution_grant(unsafe { slice::from_raw_parts(bytes, len) }, &ctx) {
        Ok(grant) => {
            unsafe { out.write(Box::into_raw(Box::new(grant))) };
            ScrapErrorCode::Ok as i32
        }
        Err(e) => error_code(e),
    }
}

/// # Safety
/// A non-null grant must be live for as long as any returned views are used.
/// The output points to distinct writable storage.
#[no_mangle]
pub unsafe extern "C" fn scrap_verified_grant_claims(
    grant: *const VerifiedGrant,
    out: *mut ScrapGrantClaims,
) -> i32 {
    if out.is_null() {
        return ScrapErrorCode::NullPointer as i32;
    }
    let Some(grant) = (unsafe { grant.as_ref() }) else {
        unsafe { out.write(ScrapGrantClaims::default()) };
        return ScrapErrorCode::NullPointer as i32;
    };
    let c = grant.claims();
    unsafe {
        out.write(ScrapGrantClaims {
            issuer: c.issuer.as_str().into(),
            audience: c.audience.as_str().into(),
            subject: c.subject.as_str().into(),
            operation: c.operation.as_str().into(),
            jti: c.jti.as_str().into(),
            commander_key: c.commander_key.as_ptr(),
            valid_from: c.valid_from,
            deadline: c.deadline,
        })
    };
    ScrapErrorCode::Ok as i32
}

/// # Safety
/// A non-null grant must be live for the duration of this call.
#[no_mangle]
pub unsafe extern "C" fn scrap_verified_grant_check_time(
    grant: *const VerifiedGrant,
    now: u64,
) -> i32 {
    let Some(grant) = (unsafe { grant.as_ref() }) else {
        return ScrapErrorCode::NullPointer as i32;
    };
    grant
        .check_time(now)
        .map_or_else(error_code, |()| ScrapErrorCode::Ok as i32)
}

/// # Safety
/// Free a handle returned by scrap_verify_execution_grant exactly once, after
/// all uses of the handle and borrowed views. NULL is allowed.
#[no_mangle]
pub unsafe extern "C" fn scrap_verified_grant_free(grant: *mut VerifiedGrant) {
    if !grant.is_null() {
        unsafe { drop(Box::from_raw(grant)) };
    }
}
