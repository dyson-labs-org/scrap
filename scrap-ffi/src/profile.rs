//! Synchronous C adapter for the authenticated mode chain. See scrap.h.
//! Only representation checks belong here. Core authenticates original bytes.
use scrap_core::{
    context::{self, Configuration, ExecutionContext, Limits, RootGrant, MAX_ITEM_BYTES},
    mode::{self, Agreement, Choice, FundingVerifier, HistoricalRequest},
    TimeWindow,
};
use std::{ffi::c_void, mem::size_of, panic, slice, str, time::Duration};

#[repr(i32)]
#[derive(Debug)]
enum Error {
    Version = -100,
    Invalid = -101,
    Unsupported = -102,
    MissingTerms = -103,
    Malformed = -104,
    Selection = -105,
    Confirmation = -106,
    Assertion = -107,
    Funding = -108,
    Assignment = -109,
    Interval = -110,
    TooLarge = -111,
    Context = -112,
    Input = -113,
    Configuration = -114,
    Signature = -115,
    WrongGrant = -116,
    WrongRequest = -117,
    WrongReceipt = -118,
    Early = -119,
    Expired = -120,
    Uncertain = -121,
    Products = -122,
    Internal = -199,
}
type Result<T> = std::result::Result<T, Error>;

impl From<mode::Error> for Error {
    fn from(error: mode::Error) -> Self {
        use context::Error as C;
        use mode::Error as M;
        match error {
            M::Unsupported => Self::Unsupported,
            M::MissingTerms => Self::MissingTerms,
            M::Malformed => Self::Malformed,
            M::Selection => Self::Selection,
            M::Confirmation => Self::Confirmation,
            M::Assertion => Self::Assertion,
            M::FundingRequired => Self::Funding,
            M::Context(c) => match c {
                C::UnsupportedProfile => Self::Unsupported,
                C::Encoding => Self::Malformed,
                C::InvalidAssignment => Self::Assignment,
                C::InvalidInterval => Self::Interval,
                C::TooLarge => Self::TooLarge,
                C::WrongContext | C::MissingBinding => Self::Context,
                C::WrongInput => Self::Input,
                C::WrongConfiguration => Self::Configuration,
                C::BadSignature => Self::Signature,
                C::WrongGrant => Self::WrongGrant,
                C::WrongRequest => Self::WrongRequest,
                C::WrongReceipt => Self::WrongReceipt,
                C::BeforeStart => Self::Early,
                C::Expired => Self::Expired,
                C::UncertainTime => Self::Uncertain,
                C::WrongProducts => Self::Products,
                C::Signing => Self::Internal,
            },
        }
    }
}

// A view is never a Rust reference on entry. Validate shape before borrowing.
#[repr(C)]
#[derive(Clone, Copy)]
struct View<T = u8> {
    data: *const T,
    len: usize,
}
type List = View<View>;

impl<T> View<T> {
    fn absent(&self) -> bool {
        self.data.is_null() && self.len == 0
    }

    // SAFETY: caller guarantees readable, initialized, immutable elements in
    // one allocation for this borrow. Pointer provenance cannot be checked.
    unsafe fn borrow(&self) -> Result<&[T]> {
        if self.data.is_null() || !self.data.is_aligned() {
            return Err(Error::Invalid);
        }
        let bytes = self.len.checked_mul(size_of::<T>()).ok_or(Error::Invalid)?;
        if bytes > isize::MAX as usize || (self.data as usize).checked_add(bytes).is_none() {
            return Err(Error::Invalid);
        }
        Ok(unsafe { slice::from_raw_parts(self.data, self.len) })
    }
}

impl View {
    unsafe fn optional(&self) -> Result<Option<&[u8]>> {
        if self.absent() {
            Ok(None)
        } else {
            unsafe { self.borrow().map(Some) }
        }
    }

    unsafe fn text(&self) -> Result<&str> {
        if self.len > MAX_ITEM_BYTES {
            return Err(Error::TooLarge);
        }
        str::from_utf8(unsafe { self.borrow()? }).map_err(|_| Error::Invalid)
    }

    unsafe fn fixed<const N: usize>(&self) -> Result<[u8; N]> {
        if self.len != N {
            return Err(Error::Invalid);
        }
        unsafe { self.borrow()? }
            .try_into()
            .map_err(|_| Error::Invalid)
    }
}

impl List {
    // Bound descriptor counts and total metadata before allocating owned
    // context fields. Actual products stay borrowed and have a separate budget.
    unsafe fn items(&self) -> Result<&[View]> {
        if self.absent() {
            return Ok(&[]);
        }
        if self.len > MAX_ITEM_BYTES {
            return Err(Error::TooLarge);
        }
        unsafe { self.borrow() }
    }

    unsafe fn metadata(&self) -> Result<&[View]> {
        let items = unsafe { self.items()? };
        let mut remaining = MAX_ITEM_BYTES;
        for item in items {
            remaining = remaining.checked_sub(item.len).ok_or(Error::TooLarge)?;
        }
        Ok(items)
    }

    unsafe fn strings(&self) -> Result<Vec<&str>> {
        unsafe { self.metadata()?.iter().map(|v| v.text()).collect() }
    }
}

#[repr(C)]
struct Assignment {
    customer: View,
    order_id: View,
    revision: u64,
    coordinator: View,
    task_id: View,
    attempt_id: View,
    predecessor: View,
    deliverable_ids: List,
    issuer: View,
    executor: View,
    recipient: View,
    input_digest: View,
    operation: View,
    recipe_version: View,
    start: u64,
    deadline: u64,
    max_output_bytes: u64,
    configuration_id: View,
    configuration_digest: View,
    configuration_revision: u64,
    external_refs: List,
}

impl Assignment {
    unsafe fn read(&self) -> Result<ExecutionContext> {
        // SAFETY: all referenced text, byte strings and arrays are covered
        // by the entry point's contract. Copy only into core's owned fields.
        unsafe {
            let configuration = if self.configuration_id.absent() {
                if !self.configuration_digest.absent() || self.configuration_revision != 0 {
                    return Err(Error::Invalid);
                }
                None
            } else {
                Some(Configuration {
                    id: self.configuration_id.text()?.into(),
                    revision: self.configuration_revision,
                    digest: self.configuration_digest.fixed()?,
                })
            };
            Ok(ExecutionContext {
                customer: self.customer.text()?.into(),
                order_id: self.order_id.text()?.into(),
                revision: self.revision,
                coordinator: self.coordinator.text()?.into(),
                task_id: self.task_id.text()?.into(),
                attempt_id: self.attempt_id.text()?.into(),
                predecessor: if self.predecessor.absent() {
                    None
                } else {
                    Some(self.predecessor.text()?.into())
                },
                deliverable_ids: self
                    .deliverable_ids
                    .metadata()?
                    .iter()
                    .map(|v| v.text().map(String::from))
                    .collect::<Result<_>>()?,
                issuer: self.issuer.text()?.into(),
                executor: self.executor.text()?.into(),
                recipient: self.recipient.text()?.into(),
                input_digest: self.input_digest.fixed()?,
                operation: self.operation.text()?.into(),
                recipe_version: self.recipe_version.text()?.into(),
                limits: Limits {
                    start: self.start,
                    deadline: self.deadline,
                    max_output_bytes: self.max_output_bytes,
                },
                configuration,
                external_refs: self
                    .external_refs
                    .metadata()?
                    .iter()
                    .map(|v| v.borrow().map(Vec::from))
                    .collect::<Result<_>>()?,
            })
        }
    }
}

#[repr(C)]
struct Root {
    jti: View,
    subject: View,
    issued_at: u64,
    expires: u64,
    has_window: u32,
    window_start: u64,
    window_end: u64,
    issuer_key: View,
    command_key: View,
    executor_key: View,
}

impl Root {
    unsafe fn read(&self) -> Result<RootGrant> {
        let window = match self.has_window {
            0 if self.window_start == 0 && self.window_end == 0 => None,
            1 => Some(TimeWindow {
                start: self.window_start,
                end: self.window_end,
            }),
            _ => return Err(Error::Invalid),
        };
        // SAFETY: caller keeps the identifier and key views valid throughout.
        unsafe {
            Ok(RootGrant {
                jti: self.jti.text()?.into(),
                subject: self.subject.text()?.into(),
                issued_at: self.issued_at,
                expires: self.expires,
                window,
                issuer_key: self.issuer_key.fixed()?,
                command_key: self.command_key.fixed()?,
                executor_key: self.executor_key.fixed()?,
            })
        }
    }
}

#[repr(C)]
struct Policy {
    required: List,
    supported: List,
    terms: View,
    mode: u32,
    payment_hash: View,
    amount_msat: u64,
    timeout_blocks: u32,
}

const EXECUTION_ONLY: u32 = 1;
const PAID: u32 = 2;

impl Policy {
    unsafe fn choice(&self) -> Result<Choice> {
        match self.mode {
            EXECUTION_ONLY
                if self.payment_hash.absent()
                    && self.amount_msat == 0
                    && self.timeout_blocks == 0 =>
            {
                Ok(Choice::ExecutionOnly)
            }
            EXECUTION_ONLY => Err(Error::Invalid),
            PAID => Ok(Choice::Paid {
                // SAFETY: the commitment is borrowed only for this copy.
                payment_hash: unsafe { self.payment_hash.fixed()? },
                amount_msat: self.amount_msat.try_into().map_err(|_| Error::Invalid)?,
                timeout_blocks: self.timeout_blocks.try_into().map_err(|_| Error::Invalid)?,
            }),
            _ => Err(Error::Unsupported),
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Instant {
    seconds: u64,
    nanos: u32,
}

impl Instant {
    fn duration(self) -> Result<Duration> {
        if self.nanos >= 1_000_000_000 {
            return Err(Error::Invalid);
        }
        Ok(Duration::new(self.seconds, self.nanos))
    }
}

#[repr(C)]
struct Bounds {
    earliest: Instant,
    latest: Instant,
}

type Callback = unsafe extern "C" fn(*const c_void, View, Instant) -> i32;

#[repr(C)]
pub struct Call {
    operation: u32,
    assignment: Assignment,
    root: Root,
    agreement: Policy,
    context: View,
    input: View,
    configuration: View,
    grant: View,
    selection: View,
    request: View,
    admission: Bounds,
    dispatch: Bounds,
    funded_and_timely: Option<Callback>,
    user_data: *const c_void,
    receipt: View,
    started_at: u64,
    products: List,
}

// Construct only inside verify, where the caller guarantees that the
// callback and its state are valid for this call.
struct Funding<'a>(&'a Call);
impl FundingVerifier for Funding<'_> {
    fn funded_and_timely(&self, request: &HistoricalRequest<'_>, latest: Duration) -> bool {
        let Some(check) = self.0.funded_and_timely else {
            return false;
        };
        let wire = request.wire();
        let view = View {
            data: wire.as_ptr(),
            len: wire.len(),
        };
        let time = Instant {
            seconds: latest.as_secs(),
            nanos: latest.subsec_nanos(),
        };
        // SAFETY: synchronous callback, no retention, mutation or unwinding.
        unsafe { check(self.0.user_data, view, time) == 1 }
    }
}

const BIND: u32 = 1;
const GRANT: u32 = 2;
const ADMIT: u32 = 3;
const DISPATCH: u32 = 4;
const HISTORY: u32 = 5;
const RECEIPT: u32 = 6;

unsafe fn verify(call: &Call) -> Result<()> {
    let policy = &call.agreement;
    // SAFETY: all borrowed data originates in this synchronous call. The
    // nested descriptors are validated before creating slices. No borrow
    // escapes into an owned object or a later invocation.
    let (job, root, required, supported, agreement_choice, terms, context, input, configuration) = unsafe {
        (
            call.assignment.read()?,
            call.root.read()?,
            policy.required.strings()?,
            policy.supported.strings()?,
            policy.choice()?,
            policy.terms.borrow()?,
            call.context.borrow()?,
            call.input.borrow()?,
            call.configuration.optional()?,
        )
    };
    let agreement = Agreement {
        required: &required,
        supported: &supported,
        terms,
        choice: agreement_choice,
    };
    let binding = agreement.bind(&job, &root, context, input, configuration)?;
    // Each entry is self-contained. Never substitute a detached grant for
    // the grant and signed selection contained in the authenticated W.
    match call.operation {
        BIND => (),
        GRANT => {
            binding.verify_grant(unsafe { call.grant.borrow()? }, unsafe {
                call.selection.borrow()?
            })?;
        }
        ADMIT | DISPATCH => {
            let admission = &call.admission;
            let admitted = binding.verify_request(
                unsafe { call.request.borrow()? },
                admission.earliest.duration()?,
                admission.latest.duration()?,
            )?;
            if call.operation == DISPATCH {
                let dispatch = &call.dispatch;
                admitted.check_dispatch(
                    dispatch.earliest.duration()?,
                    dispatch.latest.duration()?,
                    Some(&Funding(call)),
                )?;
            }
        }
        HISTORY | RECEIPT => {
            let history = binding.verify_historical_request(unsafe { call.request.borrow()? })?;
            if call.operation == RECEIPT {
                // SAFETY: each descriptor borrows actual product bytes, never
                // a digest or a caller-provided claim about their lengths.
                let products = unsafe {
                    call.products
                        .items()?
                        .iter()
                        .map(|v| v.borrow())
                        .collect::<Result<Vec<_>>>()?
                };
                history.verify_receipt(
                    unsafe { call.receipt.borrow()? },
                    call.started_at,
                    &products,
                )?;
            }
        }
        _ => return Err(Error::Unsupported),
    }
    Ok(())
}

/// Verify one execution profile operation without retaining caller storage.
///
/// # Safety
/// See scrap.h. A matching non-null call and all used views must be initialized,
/// readable and immutable for the call. Any callback must be valid, synchronous,
/// non-unwinding and honor the lifetime of the request bytes.
#[no_mangle]
pub unsafe extern "C" fn scrap_profile_verify_v1(
    version: u32,
    size: usize,
    call: *const Call,
) -> i32 {
    if version != 1 || size != size_of::<Call>() {
        return Error::Version as i32;
    }
    if call.is_null() || !call.is_aligned() || (call as usize).checked_add(size).is_none() {
        return Error::Invalid as i32;
    }
    // SAFETY: layout verified above. Readability remains the caller's guarantee.
    match panic::catch_unwind(|| unsafe { verify(&*call) }) {
        Ok(Ok(())) => 0,
        Ok(Err(error)) => error as i32,
        Err(_) => Error::Internal as i32,
    }
}
