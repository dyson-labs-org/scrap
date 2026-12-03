//! C interface to scrap_core::verify_execution_grant.
use super::ScrapErrorCode;
use scrap_core::{
    grant::MAX_GRANT_BYTES, verify_execution_grant, GrantContext, ScrapError, VerifiedGrant,
};
use std::{ptr, slice, str};

#[repr(C)]
pub struct ScrapGrantContext {
    pub issuer: ScrapTextView,
    pub issuer_key: *const u8,
    pub issuer_key_len: usize,
    pub audience: ScrapTextView,
    pub operation: ScrapTextView,
    pub now: u64,
}

impl ScrapGrantContext {
    unsafe fn read(&self) -> Result<GrantContext<'_>, ScrapErrorCode> {
        if self.issuer_key.is_null() {
            return Err(ScrapErrorCode::NullPointer);
        }
        if self.issuer_key_len != 33 {
            return Err(ScrapErrorCode::InvalidKey);
        }
        // Each view is borrowed only for the synchronous core call.
        unsafe {
            Ok(GrantContext {
                issuer: self.issuer.read()?,
                issuer_key: &*self.issuer_key.cast::<[u8; 33]>(),
                audience: self.audience.read()?,
                operation: self.operation.read()?,
                now: self.now,
            })
        }
    }
}

/// Length-delimited UTF-8 shared by trusted context and borrowed result views.
#[repr(C)]
#[derive(Default)]
pub struct ScrapTextView {
    pub data: *const u8,
    pub len: usize,
}

impl ScrapTextView {
    unsafe fn read(&self) -> Result<&str, ScrapErrorCode> {
        if self.data.is_null() {
            return Err(ScrapErrorCode::NullPointer);
        }
        if self.len > MAX_GRANT_BYTES {
            return Err(ScrapErrorCode::AuthorizationDenied);
        }
        str::from_utf8(unsafe { slice::from_raw_parts(self.data, self.len) })
            .map_err(|_| ScrapErrorCode::AuthorizationDenied)
    }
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
/// Non-null input pointers must be readable for the specified lengths. The output
/// slot must be writable and distinct from the inputs. See scrap.h for ownership.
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
    let Some(context) = (unsafe { context.as_ref() }) else {
        return ScrapErrorCode::NullPointer as i32;
    };
    if bytes.is_null() {
        return ScrapErrorCode::NullPointer as i32;
    }
    if len > MAX_GRANT_BYTES {
        return ScrapErrorCode::CborDecode as i32;
    }
    let ctx = match unsafe { context.read() } {
        Ok(ctx) => ctx,
        Err(e) => return e as i32,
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
