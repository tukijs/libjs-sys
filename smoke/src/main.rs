use ak::Utf16String;
use libgc_rust as _;
use libtextcodec_rust as _;
use libunicode_rust as _;
use libjs_rust::api::{CellRoot, ForeignCellSlot, Gc, Module, Promise, PromiseState, Realm, SourceCode, SourceTextModule, Vm};

unsafe extern "C" {
    fn libjs_smoke_loop_create() -> *mut std::ffi::c_void;
    fn libjs_smoke_loop_destroy(loop_ptr: *mut std::ffi::c_void);
}

fn main() {
    let event_loop = unsafe { libjs_smoke_loop_create() };
    assert!(!event_loop.is_null());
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
        let promise = loaded.promise().downcast::<Promise>().expect("load promise");
        assert!(matches!(promise.state(), PromiseState::Fulfilled));
        module.link(&vm).unwrap_or_else(|_| panic!("link failed"));
        let evaluated = module.evaluate(&vm).unwrap_or_else(|_| panic!("evaluation failed"));
        let promise = evaluated.promise().downcast::<Promise>().expect("evaluation promise");
        assert!(matches!(promise.state(), PromiseState::Fulfilled));
        vm.pop_execution_context();
        drop(context);
        drop(root);
    }
    unsafe { libjs_smoke_loop_destroy(event_loop) };
    println!("LibJS native archive smoke test passed");
}
