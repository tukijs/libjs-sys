//! Raw host event-loop ABI.
//!
//! Attach, dispatch, timer delivery, heap inspection, and detach run on the owning
//! VM thread. Keep callback contexts alive until detach returns, and destroy VMs
//! before detaching. The wake callback can run on other threads and must be thread safe.
//! Callbacks must not unwind through C++. Scheduling policy belongs to the host.

use std::ffi::c_void;

#[repr(C)]
pub struct Callbacks {
    pub schedule: extern "C" fn(*mut c_void, isize, u64, bool),
    pub cancel: extern "C" fn(*mut c_void, isize),
    pub wake: extern "C" fn(*mut c_void),
    pub unsupported: extern "C" fn(*mut c_void, u32),
}

unsafe extern "C" {
    pub fn libjs_native_revision() -> *const std::ffi::c_char;
    pub fn libjs_native_engine_snapshot() -> *const std::ffi::c_char;

    pub fn tuki_core_attach(callbacks: Callbacks, context: *mut c_void, wake: *mut c_void) -> bool;
    pub fn tuki_core_detach();
    pub fn tuki_core_fire_timer(id: isize) -> bool;
    pub fn tuki_core_dispatch_events() -> usize;
    pub fn tuki_core_has_events() -> bool;
}

/// Allocated GC cell bytes and backing storage, sampled on the VM's thread.
/// External bytes are the allocations reported by LibGC's cell callbacks.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct HeapStatistics {
    pub total: u64,
    pub used: u64,
    pub external: u64,
    pub array_buffers: u64,
}

unsafe extern "C" {
    pub fn tuki_heap_statistics(heap: *mut std::ffi::c_void, out: *mut HeapStatistics);
}

unsafe extern "C" {
    pub fn tuki_core_test_receiver_create() -> *mut c_void;
    pub fn tuki_core_test_receiver_destroy(receiver: *mut c_void);
    pub fn tuki_core_test_receiver_calls(receiver: *mut c_void) -> u64;
    pub fn tuki_core_test_receiver_start(receiver: *mut c_void, nanoseconds: u64);
    pub fn tuki_core_test_receiver_cancel(receiver: *mut c_void);
    pub fn tuki_core_test_defer_from_thread(receiver: *mut c_void);
}

/// Receives borrowed UTF-8 diagnostic JSON on the owning VM thread.
/// Graph nodes include collector-reported edges, cell allocation bytes, reported
/// external bytes, and CellKind. Addresses identify cells only within the capture.
pub type HeapJsonSink = unsafe extern "C" fn(*mut c_void, *const u8, usize);

unsafe extern "C" {
    pub fn tuki_heap_census(heap: *mut c_void, context: *mut c_void, sink: HeapJsonSink);
    pub fn tuki_heap_graph(heap: *mut c_void, context: *mut c_void, sink: HeapJsonSink);
}
