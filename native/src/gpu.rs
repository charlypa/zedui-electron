use gpui::Window;
use serde_json::{Value, json};

#[cfg(not(target_os = "macos"))]
pub fn report(window: &Window) -> Value {
    let backend = if cfg!(target_os = "windows") {
        "Direct3D 11"
    } else {
        "Vulkan"
    };
    match window.gpu_specs() {
        Some(adapter) => json!({
            "backend": backend,
            "source": "GPUI Window::gpu_specs",
            "device_name": adapter.device_name,
            "driver_name": adapter.driver_name,
            "driver_info": adapter.driver_info,
            "is_software_emulated": adapter.is_software_emulated,
        }),
        None => {
            json!({"backend": backend, "source": "GPUI Window::gpu_specs", "device_name": null, "is_software_emulated": null})
        }
    }
}

#[cfg(target_os = "macos")]
pub fn report(window: &Window) -> Value {
    use objc::{
        class, msg_send,
        runtime::{BOOL, NO, Object},
        sel, sel_impl,
    };
    use raw_window_handle::{HasWindowHandle, RawWindowHandle};
    use std::ffi::CStr;

    let device = (|| {
        let handle = HasWindowHandle::window_handle(window).ok()?;
        let RawWindowHandle::AppKit(handle) = handle.as_raw() else {
            return None;
        };
        // This runs on AppKit's main thread. GPUI owns the view for the duration of the
        // callback and its makeBackingLayer implementation returns its renderer's layer.
        unsafe {
            let view = handle.ns_view.as_ptr().cast::<Object>();
            let layer: *mut Object = msg_send![view, layer];
            let is_metal: BOOL = msg_send![layer, isKindOfClass: class!(CAMetalLayer)];
            if is_metal == NO {
                return None;
            }
            let device: *mut Object = msg_send![layer, device];
            let name: *mut Object = msg_send![device, name];
            let utf8: *const std::ffi::c_char = msg_send![name, UTF8String];
            if utf8.is_null() {
                return None;
            }
            Some(CStr::from_ptr(utf8).to_string_lossy().into_owned())
        }
    })();
    json!({
        "backend": "Metal",
        "source": "GPUI NSView.layer.device.name",
        "device_name": device,
        "is_software_emulated": null
    })
}
