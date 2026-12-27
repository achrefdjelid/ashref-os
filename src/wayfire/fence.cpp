/* Ashref OS: a program that runs in a sandbox gets a window, and nothing else of the desktop.
 *
 * Wayfire offers every program all it can do: pictures of the whole screen, the clipboard, a keyboard and a mouse of its own, the
 * screen lock. Programs that stand beside the desktop need that. For a program in a sandbox it was a door in the wall: it had none
 * of the person's files, but it could have looked at them on the screen, or typed into an open terminal.
 *
 * The sandbox tells the desktop which connections come from inside (the protocol "security-context": Flatpak does it by itself,
 * ashref-sandbox and ashref-guard through ashref.core.fence). Those programs see only what stands in ALLOWED. It is a list of what
 * is allowed, not of what isn't: whatever a later Wayfire brings along stays outside until somebody has looked at it.
 * Pictures of the screen are still possible for them, through the portal, which asks the person first.
 */
#include <cstring>
#include <set>
#include <string>
#include <wayfire/core.hpp>
#include <wayfire/plugin.hpp>
#include <wayfire/util/log.hpp>
extern "C"
{
#include <wlr/types/wlr_security_context_v1.h>
}

static const std::set<std::string> ALLOWED = {
    /* windows and what is drawn in them */
    "wl_compositor", "wl_subcompositor", "wl_shm", "wl_output", "wl_drm", "zwp_linux_dmabuf_v1", "xdg_wm_base", "gtk_shell1", "org_kde_kwin_server_decoration_manager",
    "zxdg_decoration_manager_v1", "wp_viewporter", "wp_fractional_scale_manager_v1", "wp_single_pixel_buffer_manager_v1", "wp_presentation", "wp_linux_drm_syncobj_manager_v1",
    "wp_tearing_control_manager_v1", "wp_content_type_manager_v1", "wp_alpha_modifier_v1", "wp_cursor_shape_manager_v1", "xdg_wm_dialog_v1", "xdg_toplevel_icon_manager_v1",
    "zxdg_output_manager_v1", "xdg_activation_v1", "zxdg_exporter_v1", "zxdg_exporter_v2", "zxdg_importer_v1", "zxdg_importer_v2", "wl_fixes",
    /* keys and pointer while its own window has them; the clipboard while its window is in use */
    "wl_seat", "wl_data_device_manager", "zwp_primary_selection_device_manager_v1", "zwp_text_input_manager_v1", "zwp_text_input_manager_v3", "zwp_pointer_gestures_v1",
    "zwp_relative_pointer_manager_v1", "zwp_pointer_constraints_v1", "zwp_tablet_manager_v2", "zwp_keyboard_shortcuts_inhibit_manager_v1",
    /* a film keeps the screen on */
    "zwp_idle_inhibit_manager_v1",
};

static bool may_see(const wl_client *client, const wl_global *global, void *data)
{
    auto manager = static_cast<wlr_security_context_manager_v1*>(data);
    if (!wlr_security_context_manager_v1_lookup_client(manager, client))
    {
        return true;
    }

    auto what = wl_global_get_interface(global);
    return what && ALLOWED.count(what->name);
}

class ashref_fence_t : public wf::plugin_interface_t
{
  public:
    void init() override
    {
        auto display = wf::get_core().display;
        auto manager = wlr_security_context_manager_v1_create(display);
        if (!manager)
        {
            LOGE("ashref-fence: sandboxed programs can't be told from others");
            return;
        }

        wl_display_set_global_filter(display, may_see, manager);
    }

    /* The programs already running were promised this, so it stays until the desktop ends. */
    bool is_unloadable() override
    {
        return false;
    }
};

DECLARE_WAYFIRE_PLUGIN(ashref_fence_t);
