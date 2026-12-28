use libjs_sys::ak::Utf16String;
use libjs_sys::libjs_rust::api::{
    CellRoot, ForeignCellSlot, Gc, Module, PauseReason, Promise, PromiseState, Realm, ResumeMode,
    Script, SourceCode, SourceTextModule, UpdateOriginalBindings, Utf16View, Vm,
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
        // A VM embedded on this thread need not be LibJS's thread-default VM.
        // Every debugger callback must receive its actual owner explicitly.
        vm.enable_debugging();
        let polls = std::rc::Rc::new(std::cell::Cell::new(0));
        let sources = std::rc::Rc::new(std::cell::Cell::new(0));
        let pauses = std::rc::Rc::new(std::cell::Cell::new(0));
        let owner = &*vm as *const Vm as usize;
        let poll_count = polls.clone();
        vm.debugger().unwrap().set_host_poll_callback(move |vm| {
            assert_eq!(vm as *const Vm as usize, owner);
            poll_count.set(poll_count.get() + 1);
        });
        let source_count = sources.clone();
        vm.debugger().unwrap().set_source_callback(move |vm, _| {
            assert_eq!(vm as *const Vm as usize, owner);
            source_count.set(source_count.get() + 1);
        });
        let pause_count = pauses.clone();
        vm.debugger().unwrap().set_pause_callback(move |vm, pause| {
            assert_eq!(pause.reason, PauseReason::Breakpoint);
            assert_eq!(pause.source_range.as_ref().unwrap().start.line, 3);
            let debugger = vm.debugger().unwrap();
            let expression = Utf16String::from_utf8("value + 1");
            let result = debugger
                .evaluate_in_frame(
                    vm,
                    pause.execution_context(0),
                    Utf16View::of_string(&expression),
                    UpdateOriginalBindings::No,
                )
                .unwrap();
            assert_eq!(result.as_f64(), 42.0);
            pause_count.set(pause_count.get() + 1);
            debugger.continue_execution(ResumeMode::Continue);
        });
        let filename = Utf16String::from_utf8("debugger-smoke.js");
        let source = Utf16String::from_utf8(
            "function nested(value) {\n    const local = value;\n    return local + 1;\n}\nnested(41);",
        );
        let positions = libjs_sys::libjs_rust::api::breakpoint_positions_for_source(
            &source,
            libjs_sys::libjs_rust::api::ProgramType::Script,
            1,
        );
        let position = positions
            .iter()
            .find(|position| position.line == 3)
            .unwrap();
        vm.debugger()
            .unwrap()
            .add_breakpoint_at_position(
                Utf16View::of_string(&filename),
                position.line,
                position.column,
            )
            .unwrap();
        let script = Script::parse_with_filename(&vm, &source, realm, "debugger-smoke.js")
            .unwrap_or_else(|_| panic!("debugger smoke parse failed"));
        vm.run_script(script, None).unwrap();
        assert!(polls.get() > 0);
        assert!(sources.get() > 0);
        assert_eq!(pauses.get(), 1);
        vm.disable_debugging();

        unsafe extern "C" fn receive_graph(
            context: *mut std::ffi::c_void,
            bytes: *const u8,
            length: usize,
        ) {
            // SAFETY: The native adapter lends these bytes synchronously. The
            // caller owns the output until tuki_heap_graph returns.
            let output = unsafe { &mut *context.cast::<Vec<u8>>() };
            output.extend_from_slice(unsafe { std::slice::from_raw_parts(bytes, length) });
        }
        let mut graph_bytes = Vec::new();
        // SAFETY: This thread owns the live VM and no native data escapes the callback.
        unsafe {
            ffi::tuki_heap_graph(
                vm.heap().raw().cast(),
                (&raw mut graph_bytes).cast(),
                receive_graph,
            );
        }
        let graph: serde_json::Value = serde_json::from_slice(&graph_bytes).unwrap();
        let graph = graph.as_object().unwrap();
        assert!(graph.len() > 1);
        for (key, node) in graph {
            if key == "stack_frames" {
                continue;
            }
            assert!(node["cell_size"].as_u64().unwrap() > 0);
            assert!(node["external_size"].as_u64().is_some());
            assert!(node["cell_kind"].as_u64().unwrap() <= 5);
        }

        vm.enable_debugging();
        let stages = std::rc::Rc::new(std::cell::Cell::new(0));
        let observed_stages = stages.clone();
        vm.debugger().unwrap().set_pause_callback(move |vm, pause| {
            let stage = observed_stages.get();
            let debugger = vm.debugger().unwrap();
            let mode = match stage {
                0 => {
                    assert_eq!(pause.reason, PauseReason::Breakpoint);
                    assert_eq!(pause.source_range.as_ref().unwrap().start.line, 4);
                    ResumeMode::StepInto
                }
                1 => {
                    assert_eq!(pause.reason, PauseReason::Step);
                    assert_eq!(
                        Utf16View::of_fly_string(&pause.execution_context(0).function_name())
                            .to_utf8(),
                        "nested"
                    );
                    ResumeMode::StepOut
                }
                2 => {
                    assert_eq!(pause.reason, PauseReason::Step);
                    ResumeMode::Continue
                }
                _ => panic!("unexpected debugger pause"),
            };
            observed_stages.set(stage + 1);
            debugger.continue_execution(mode);
        });
        let source = Utf16String::from_utf8(
            "function nested(value) {\n    return value + 1;\n}\nconst result = nested(41);\nif (result !== 42) throw new Error('wrong result');",
        );
        let positions = libjs_sys::libjs_rust::api::breakpoint_entry_positions_for_source(
            &source,
            libjs_sys::libjs_rust::api::ProgramType::Script,
            1,
        );
        let position = positions
            .iter()
            .find(|position| position.line == 4)
            .unwrap();
        let filename = Utf16String::from_utf8("debugger-step.js");
        vm.debugger()
            .unwrap()
            .add_breakpoint_at_position(
                Utf16View::of_string(&filename),
                position.line,
                position.column,
            )
            .unwrap();
        let script = Script::parse_with_filename(&vm, &source, realm, "debugger-step.js")
            .unwrap_or_else(|_| panic!("step smoke parse failed"));
        vm.run_script(script, None).unwrap();
        assert_eq!(stages.get(), 3);
        vm.disable_debugging();

        vm.pop_execution_context();
        drop(context);
        drop(root);
    }
    unsafe { ffi::tuki_core_detach() };
    println!("LibJS native archive smoke test passed");
}
