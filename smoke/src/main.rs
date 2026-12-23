use libjs_sys::ak::Utf16String;
use libjs_sys::libjs_rust::api::{
    CellRoot, ForeignCellSlot, Gc, Module, Promise, PromiseState, Realm, SourceCode,
    SourceTextModule, Vm,
};

use libjs_sys::ffi;

extern "C" fn schedule(_: *mut std::ffi::c_void, _: isize, _: u64, _: bool) {}
extern "C" fn cancel(_: *mut std::ffi::c_void, _: isize) {}
extern "C" fn wake(_: *mut std::ffi::c_void) {}
extern "C" fn unsupported(_: *mut std::ffi::c_void, _: u32) {
    std::process::abort();
}

fn main() {
    // SAFETY: the bridge returns process-lifetime NUL-terminated constants.
    unsafe {
        assert_eq!(
            std::ffi::CStr::from_ptr(ffi::libjs_native_revision())
                .to_str()
                .unwrap(),
            libjs_sys::LADYBIRD_REVISION
        );
        assert_eq!(
            std::ffi::CStr::from_ptr(ffi::libjs_native_engine_snapshot())
                .to_str()
                .unwrap(),
            libjs_sys::ENGINE_SNAPSHOT
        );
    }

    let callbacks = ffi::Callbacks {
        schedule,
        cancel,
        wake,
        unsupported,
    };
    // SAFETY: this smoke VM and its adapter live on this thread. Callbacks retain no pointers.
    assert!(unsafe {
        ffi::tuki_core_attach(callbacks, std::ptr::null_mut(), std::ptr::null_mut())
    });
    {
        let vm = Vm::create();
        let context = Realm::initialize_host_defined_realm(&vm, None, None)
            .unwrap_or_else(|_| panic!("realm initialization failed"));
        let realm = context.realm().expect("realm");
        let root = CellRoot::new(realm);
        let identity = "file:///smoke.mjs";
        let code = SourceCode::create(
            Utf16String::from_utf8(identity),
            Utf16String::from_utf8("if (6 * 7 !== 42) throw new Error('smoke failed');"),
        );
        let module: Gc<Module> = SourceTextModule::parse(&vm, code, realm, identity)
            .unwrap_or_else(|_| panic!("parse failed"))
            .upcast();
        let loaded = module.load_requested_modules(&vm, ForeignCellSlot::empty());
        let promise = loaded
            .promise()
            .downcast::<Promise>()
            .expect("load promise");
        assert!(matches!(promise.state(), PromiseState::Fulfilled));
        module.link(&vm).unwrap_or_else(|_| panic!("link failed"));
        let evaluated = module
            .evaluate(&vm)
            .unwrap_or_else(|_| panic!("evaluation failed"));
        let promise = evaluated
            .promise()
            .downcast::<Promise>()
            .expect("evaluation promise");
        assert!(matches!(promise.state(), PromiseState::Fulfilled));
        vm.pop_execution_context();
        drop(context);
        drop(root);
    }
    unsafe { ffi::tuki_core_detach() };
    println!("LibJS native archive smoke test passed");
}
