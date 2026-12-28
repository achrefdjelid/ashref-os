/* Ashref OS: the title bar of programs that bring none of their own.
 *
 * Our applications, and most others, draw their title bars themselves. Some leave it to the desktop: Spotify, many games, older programs.
 * Wayfire's own "decoration" gives those a grey strip with a large title and dull signs. This plugin takes its place: the colours, the font,
 * the side and the shape of the buttons are those of the template in use (ashref.core.wfconfig), the title stands in the middle in the size
 * our applications use, the window has round corners at the top, a fine line and a soft shadow. A window that fills the screen, or a part
 * of it, has straight edges and no shadow.
 *
 * The bar and the shadow are worked out by the graphics chip where something has changed; title and buttons are drawn once, and kept.
 */
#include <algorithm>
#include <cmath>
#include <linux/input-event-codes.h>
#include <memory>
#include <sstream>
#include <vector>
#include <wayfire/core.hpp>
#include <wayfire/opengl.hpp>
#include <wayfire/option-wrapper.hpp>
#include <wayfire/output.hpp>
#include <wayfire/plugin.hpp>
#include <wayfire/plugins/common/cairo-util.hpp>
#include <wayfire/scene-input.hpp>
#include <wayfire/scene-operations.hpp>
#include <wayfire/scene-render.hpp>
#include <wayfire/signal-definitions.hpp>
#include <wayfire/toplevel-view.hpp>
#include <wayfire/toplevel.hpp>
#include <wayfire/txn/transaction-manager.hpp>
#include <wayfire/window-manager.hpp>
#include <wayfire/workarea.hpp>
#include <wayfire/nonstd/wlroots-full.hpp>
extern "C"
{
#include <wlr/xcursor.h>
}

namespace
{
constexpr int HIGH   = 36;                     /* the bar, in logical pixels */
constexpr int EDGE   = 1;                      /* the line at the other sides */
constexpr int REACH  = 34;                     /* how far the shadow goes */
constexpr int GRAB   = 7;                      /* a window can be pulled larger this far outside of it, */
constexpr int INSIDE = 4;                      /* and this far inside its bar */
constexpr int FAR    = 18;                     /* near a corner both sides are pulled */
constexpr int STEP   = 37, BESIDE = 4;         /* from button to button, and from the edge to the first */
constexpr uint32_t TWICE = 350;                /* ms between two presses that belong together */

enum part_t { NOTHING, BAR, CLOSE, MAXIMIZE, MINIMIZE };

struct look_t
{
    wf::option_wrapper_t<wf::color_t> back{"ashref-frame/back"}, idle{"ashref-frame/idle"}, text{"ashref-frame/text"}, line{"ashref-frame/line"};
    wf::option_wrapper_t<std::string> font{"ashref-frame/font"}, controls{"ashref-frame/controls"};
    wf::option_wrapper_t<int> corner{"ashref-frame/corner"}, key{"ashref-frame/key"};
    wf::option_wrapper_t<double> shade{"ashref-frame/shade"};
    OpenGL::program_t program;
};

const char *vertex = R"(
#version 100
attribute highp vec2 position;
attribute highp vec2 uv_in;
varying highp vec2 at;
uniform mat4 mvp;
void main() {
    gl_Position = mvp * vec4(position, 0.0, 1.0);
    at = uv_in;
})";

/* at counts from the middle of the window; only the upper corners are round */
const char *fragment = R"(
#version 100
precision highp float;
varying highp vec2 at;
uniform vec2 half_size;
uniform float corner;
uniform float dot_size;
uniform float reach;
uniform float shade;
uniform vec4 back;
uniform vec4 line;
float away(vec2 p) {
    float r = p.y < 0.0 ? corner : 0.0;
    vec2 d = abs(p) - half_size + vec2(r);
    return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - r;
}
void main() {
    float d = away(at);
    float inside = clamp(0.5 - d / dot_size, 0.0, 1.0);
    float rim = clamp((d + 1.0) / dot_size + 0.5, 0.0, 1.0) * line.a;
    vec4 window = vec4(mix(back.rgb, line.rgb, rim), 1.0) * inside;
    float s = clamp(1.0 - (away(at - vec2(0.0, 7.0)) + 7.0) / reach, 0.0, 1.0);
    gl_FragColor = window + vec4(0.0, 0.0, 0.0, shade * s * s * s) * (1.0 - inside);
})";

class frame_node_t : public wf::scene::node_t, public wf::pointer_interaction_t, public wf::touch_interaction_t
{
  public:
    std::weak_ptr<wf::toplevel_view_interface_t> owner;
    look_t& look;
    wf::dimensions_t size{0, 0};               /* of the window with its frame */
    wf::simple_texture_t title, keys;
    wf::geometry_t title_box{0, 0, 0, 0}, keys_box{0, 0, 0, 0};
    bool stale = true;
    float drawn_scale = 0;

    frame_node_t(wayfire_toplevel_view view, look_t& look) : node_t(false), owner(view->weak_from_this()), look(look)
    {
        size = wf::dimensions(view->get_geometry());
    }

    std::string stringify() const override
    {
        return "ashref-frame";
    }

    /* A window that is held at an edge of the screen has no frame but the bar. */
    static bool is_free(const wf::toplevel_state_t& state)
    {
        return !state.tiled_edges && !state.fullscreen;
    }

    static wf::decoration_margins_t margins(const wf::toplevel_state_t& state)
    {
        if (state.fullscreen)
        {
            return {0, 0, 0, 0};
        }

        const int edge = is_free(state) ? EDGE : 0;
        return {.left = edge, .right = edge, .bottom = edge, .top = HIGH};
    }

    bool loose() const
    {
        auto view = owner.lock();
        return view && is_free(view->toplevel()->current());
    }

    bool shown() const
    {
        auto view = owner.lock();
        return view && !view->toplevel()->current().fullscreen;
    }

    /* The window with its frame; the program's own picture begins at 0, 0. */
    wf::geometry_t frame() const
    {
        const int edge = loose() ? EDGE : 0;
        return {-edge, -HIGH, size.width, size.height};
    }

    static wf::geometry_t grown(wf::geometry_t g, int by)
    {
        return {g.x - by, g.y - by, g.width + 2 * by, g.height + 2 * by};
    }

    wf::geometry_t get_bounding_box() override
    {
        return !shown() ? wf::geometry_t{0, 0, 0, 0} : loose() ? grown(frame(), REACH) : frame();
    }

    /* What the program draws over in any case. */
    wf::geometry_t content() const
    {
        const auto f   = frame();
        const int edge = loose() ? EDGE : 0;
        return {0, 0, std::max(0, f.width - 2 * edge), std::max(0, f.height - HIGH - edge)};
    }

    void again()
    {
        stale = true;
        if (auto view = owner.lock())
        {
            view->damage();
        }
    }

    void resize()
    {
        if (auto view = owner.lock())
        {
            view->damage();
            size  = wf::dimensions(view->get_geometry());
            stale = true;
            view->damage();
        }
    }

    void gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push_damage, wf::output_t *shown_on) override;

    /* -- the buttons */
    bool left_side() const
    {
        return std::string(look.controls).back() == ':';
    }

    std::vector<part_t> parts() const
    {
        auto view = owner.lock();
        std::vector<part_t> all;
        std::string names = look.controls;
        std::replace(names.begin(), names.end(), ':', ',');
        std::stringstream list(names);
        auto least = view ? view->toplevel()->get_min_size() : wf::dimensions_t{0, 0}, most = view ? view->toplevel()->get_max_size() : wf::dimensions_t{0, 0};
        const bool fixed = (most.width > 0) && (least == most);
        for (std::string name; std::getline(list, name, ',');)
        {
            if (name == "close")
            {
                all.push_back(CLOSE);
            } else if (view && view->parent)       /* a question of another window: it is answered or closed */
            {
                continue;
            } else if ((name == "maximize") && !fixed)
            {
                all.push_back(MAXIMIZE);
            } else if (name == "minimize")
            {
                all.push_back(MINIMIZE);
            }
        }

        return all;
    }

    wf::geometry_t keys_place(size_t count) const
    {
        const auto f = frame();
        const int w  = count * STEP;
        return {left_side() ? f.x + BESIDE : f.x + f.width - BESIDE - w, f.y, w, HIGH};
    }

    part_t part_at(wf::pointf_t at) const
    {
        const auto all = parts();
        const auto box = keys_place(all.size());
        if (box & at)
        {
            const size_t n = (at.x - box.x) / STEP;
            return n < all.size() ? all[n] : BAR;
        }

        return at.y < 0 ? BAR : NOTHING;
    }

    uint32_t edges_at(wf::pointf_t at) const
    {
        if (!loose())
        {
            return 0;
        }

        const auto f = frame();
        const double l = at.x - f.x, r = f.x + f.width - at.x, t = at.y - f.y, b = f.y + f.height - at.y;
        if (std::min({l, r, t, b}) > INSIDE)
        {
            return 0;
        }

        uint32_t edges = 0;
        edges |= l < FAR ? WLR_EDGE_LEFT : r < FAR ? WLR_EDGE_RIGHT : 0;
        edges |= t < FAR ? WLR_EDGE_TOP : b < FAR ? WLR_EDGE_BOTTOM : 0;
        if (((l <= INSIDE) || (r <= INSIDE)) && (t >= FAR) && (b >= FAR))
        {
            edges &= WLR_EDGE_LEFT | WLR_EDGE_RIGHT;
        }

        return edges;
    }

    /* -- drawing */
    static void ink(cairo_t *cr, wf::color_t c, double alpha)
    {
        cairo_set_source_rgba(cr, c.r, c.g, c.b, alpha);
    }

    static void round_box(cairo_t *cr, double x, double y, double w, double h, double r)
    {
        r = std::min({r, w / 2, h / 2});
        cairo_new_sub_path(cr);
        cairo_arc(cr, x + w - r, y + r, r, -M_PI / 2, 0);
        cairo_arc(cr, x + w - r, y + h - r, r, 0, M_PI / 2);
        cairo_arc(cr, x + r, y + h - r, r, M_PI / 2, M_PI);
        cairo_arc(cr, x + r, y + r, r, M_PI, 1.5 * M_PI);
        cairo_close_path(cr);
    }

    static cairo_t *sheet(int w, int h, float scale)
    {
        auto on = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, std::max(1, (int)std::ceil(w * scale)), std::max(1, (int)std::ceil(h * scale)));
        auto cr = cairo_create(on);
        cairo_surface_destroy(on);
        cairo_scale(cr, scale, scale);
        return cr;
    }

    static void hand_over(cairo_t *cr, wf::simple_texture_t& to)
    {
        cairo_surface_flush(cairo_get_target(cr));
        cairo_surface_upload_to_texture(cairo_get_target(cr), to);
        cairo_destroy(cr);
    }

    void draw_title(wayfire_toplevel_view view, float scale, int beside)
    {
        const auto f   = frame();
        const int room = f.width - 2 * beside;
        title_box = {0, 0, 0, 0};
        auto name = view->get_title();
        if ((room < 24) || name.empty())
        {
            return;
        }

        auto probe  = sheet(1, 1, scale);
        auto layout = pango_cairo_create_layout(probe);
        auto font   = pango_font_description_from_string((std::string(look.font) + " Semi-Bold").c_str());
        pango_font_description_set_absolute_size(font, 14 * PANGO_SCALE);
        pango_layout_set_font_description(layout, font);
        pango_font_description_free(font);
        pango_layout_set_text(layout, name.c_str(), -1);
        pango_layout_set_single_paragraph_mode(layout, true);
        int w, h;
        pango_layout_get_pixel_size(layout, &w, &h);
        if (w > room)
        {
            pango_layout_set_ellipsize(layout, PANGO_ELLIPSIZE_END);
            pango_layout_set_width(layout, room * PANGO_SCALE);
            pango_layout_get_pixel_size(layout, &w, &h);
        }

        title_box = {f.x + (f.width - w) / 2, f.y, w, HIGH};
        auto cr = sheet(w, HIGH, scale);
        ink(cr, look.text, view->activated ? 1.0 : 0.62);
        cairo_move_to(cr, 0, (HIGH - h) / 2.0);
        pango_cairo_update_layout(cr, layout);
        pango_cairo_show_layout(cr, layout);
        g_object_unref(layout);
        cairo_destroy(probe);
        hand_over(cr, title);
    }

    void draw_keys(wayfire_toplevel_view view, float scale, const std::vector<part_t>& all)
    {
        keys_box = keys_place(all.size());
        auto cr  = sheet(keys_box.width, HIGH, scale);
        const double quiet = view->activated ? 1.0 : 0.62, high = 24, wide = look.key < 12 ? 28 : 24;
        const wf::color_t text = look.text;
        for (size_t i = 0; i < all.size(); i++)
        {
            const double x = (i + 0.5) * STEP, y = HIGH / 2.0;
            const bool lit = hot == all[i];
            round_box(cr, x - wide / 2, y - high / 2, wide, high, look.key);
            if (lit && (all[i] == CLOSE))
            {
                cairo_set_source_rgba(cr, 0.94, 0.34, 0.29, held ? 0.8 : 1);
            } else
            {
                ink(cr, text, lit ? (held ? 0.28 : 0.20) : 0.11 * quiet);
            }

            cairo_fill(cr);
            if (lit && (all[i] == CLOSE))
            {
                cairo_set_source_rgba(cr, 1, 1, 1, 1);
            } else
            {
                ink(cr, text, lit ? 1 : quiet);
            }

            cairo_set_line_width(cr, 1.7);
            cairo_set_line_cap(cr, CAIRO_LINE_CAP_ROUND);
            cairo_set_line_join(cr, CAIRO_LINE_JOIN_ROUND);
            if (all[i] == CLOSE)
            {
                for (int side : {-1, 1})
                {
                    cairo_move_to(cr, x - 3.8, y - 3.8 * side);
                    cairo_line_to(cr, x + 3.8, y + 3.8 * side);
                }
            } else if (all[i] == MINIMIZE)
            {
                cairo_move_to(cr, x - 4, y + 3.6);
                cairo_line_to(cr, x + 4, y + 3.6);
            } else if (view->toplevel()->current().tiled_edges == wf::TILED_EDGES_ALL)
            {
                round_box(cr, x - 4.6, y - 1.8, 6.4, 6.4, 1.6);          /* back to its own size: two sheets */
                cairo_new_sub_path(cr);
                cairo_move_to(cr, x - 1.6, y - 4.6);
                cairo_line_to(cr, x + 3.0, y - 4.6);
                cairo_arc(cr, x + 3.0, y - 3.0, 1.6, -M_PI / 2, 0);
                cairo_line_to(cr, x + 4.6, y + 1.6);
            } else
            {
                round_box(cr, x - 3.8, y - 3.8, 7.6, 7.6, 1.6);
            }

            cairo_stroke(cr);
        }

        hand_over(cr, keys);
    }

    /* Called while the graphics chip is at hand. */
    void prepare(float scale)
    {
        auto view = owner.lock();
        if (!view || (!stale && (scale == drawn_scale)))
        {
            return;
        }

        const auto all = parts();
        draw_keys({view.get()}, scale, all);
        draw_title({view.get()}, scale, keys_box.width + BESIDE + 10);
        stale = false;
        drawn_scale = scale;
    }

    /* -- hands */
    std::optional<wf::scene::input_node_t> find_node_at(const wf::pointf_t& at) override
    {
        if (!shown() || (content() & at) || !((loose() ? grown(frame(), GRAB) : frame()) & at))
        {
            return {};
        }

        return wf::scene::input_node_t{this, at};
    }

    wf::pointer_interaction_t& pointer_interaction() override
    {
        return *this;
    }

    wf::touch_interaction_t& touch_interaction() override
    {
        return *this;
    }

    void handle_pointer_enter(wf::pointf_t at) override
    {
        handle_pointer_motion(at, 0);
    }

    void handle_pointer_leave() override
    {
        down = held = false;
        point(NOTHING);
    }

    void handle_pointer_motion(wf::pointf_t at, uint32_t) override
    {
        here = at;
        if (down)
        {
            if (std::hypot(at.x - began.x, at.y - began.y) > 3)
            {
                down = false;
                move();
            }

            return;
        }

        const uint32_t edges = held ? 0 : edges_at(at);
        const bool over = edges && !on_key(at);
        wf::get_core().set_cursor(over ? wlr_xcursor_get_resize_name((wlr_edges)edges) : "default");
        point(over ? NOTHING : part_at(at));
    }

    void handle_pointer_button(const wlr_pointer_button_event& event) override
    {
        if (event.button != BTN_LEFT)
        {
            return;
        }

        if (event.state == WL_POINTER_BUTTON_STATE_PRESSED)
        {
            press(here, event.time_msec);
        } else
        {
            let_go(here);
        }
    }

    void handle_touch_down(uint32_t time, int finger, wf::pointf_t at) override
    {
        if (finger == 0)
        {
            here = at;
            point(part_at(at));
            press(at, time);
        }
    }

    void handle_touch_motion(uint32_t, int finger, wf::pointf_t at) override
    {
        if (finger == 0)
        {
            handle_pointer_motion(at, 0);
        }
    }

    void handle_touch_up(uint32_t, int finger, wf::pointf_t) override
    {
        if (finger == 0)
        {
            let_go(here);
            point(NOTHING);
        }
    }

  private:
    part_t hot = NOTHING, pressed = NOTHING;   /* what is under the pointer; the button that was pressed */
    bool held  = false, down = false;          /* a button is held; the bar is held and has not moved yet */
    wf::pointf_t here{0, 0}, began{0, 0};
    uint32_t last = 0;

    bool on_key(wf::pointf_t at) const
    {
        /* the upper edge of a button still pulls the window, the button itself does not */
        return (part_at(at) > BAR) && (at.y > -HIGH + 6);
    }

    void point(part_t at)
    {
        at = at == BAR ? NOTHING : at;
        if (at != hot)
        {
            hot = at;
            again();
        }
    }

    void press(wf::pointf_t at, uint32_t time)
    {
        auto view = owner.lock();
        if (!view)
        {
            return;
        }

        if (auto edges = edges_at(at); edges && !on_key(at))
        {
            wf::get_core().default_wm->resize_request({view.get()}, edges);
            return;
        }

        pressed = part_at(at);
        if (pressed > BAR)
        {
            held = true;
            again();
        } else if (pressed == BAR)
        {
            if (last && (time - last < TWICE))
            {
                last = 0;
                resize_whole();
                return;
            }

            last  = time;
            down  = true;
            began = at;
        }
    }

    void let_go(wf::pointf_t at)
    {
        const part_t was = pressed;
        const bool on    = held && (part_at(at) == was);
        const bool again_now = held;
        held    = down = false;
        pressed = NOTHING;
        if (again_now)
        {
            again();
        }

        auto view = owner.lock();
        if (!on || !view)
        {
            return;
        }

        if (was == CLOSE)
        {
            view->close();
        } else if (was == MINIMIZE)
        {
            wf::get_core().default_wm->minimize_request({view.get()}, true);
        } else
        {
            resize_whole();
        }
    }

    void move()
    {
        last = 0;
        if (auto view = owner.lock())
        {
            wf::get_core().default_wm->move_request({view.get()});
        }
    }

    void resize_whole()
    {
        auto view = owner.lock();
        for (part_t p : parts())
        {
            if (view && (p == MAXIMIZE))
            {
                wf::get_core().default_wm->tile_request({view.get()}, view->pending_tiled_edges() == wf::TILED_EDGES_ALL ? 0 : wf::TILED_EDGES_ALL);
                return;
            }
        }
    }
};

class frame_instance_t : public wf::scene::render_instance_t
{
    std::shared_ptr<frame_node_t> self;
    wf::scene::damage_callback push;
    wf::signal::connection_t<wf::scene::node_damage_signal> on_damage = [=] (wf::scene::node_damage_signal *ev)
    {
        push(ev->region);
    };

  public:
    frame_instance_t(frame_node_t *node, wf::scene::damage_callback push) : push(push)
    {
        self = std::dynamic_pointer_cast<frame_node_t>(node->shared_from_this());
        self->connect(&on_damage);
    }

    void schedule_instructions(std::vector<wf::scene::render_instruction_t>& instructions, const wf::render_target_t& target, wf::region_t& damage) override
    {
        auto mine = damage & self->get_bounding_box();
        mine ^= self->content();                   /* there the program's own picture lies above it */
        if (!mine.empty())
        {
            instructions.push_back({.instance = this, .target = target, .damage = std::move(mine)});
        }
    }

    void render(const wf::render_target_t& target, const wf::region_t& region) override
    {
        auto view = self->owner.lock();
        if (!view)
        {
            return;
        }

        const auto f     = self->frame();
        const auto b     = self->get_bounding_box();
        const bool free_ = self->loose();
        const float x = f.x + f.width / 2.0f, y = f.y + f.height / 2.0f, l = b.x, t = b.y, r = b.x + b.width, u = b.y + b.height;
        const float at[] = {l, t, r, t, r, u, l, u}, uv[] = {l - x, t - y, r - x, t - y, r - x, u - y, l - x, u - y};
        const wf::color_t back = view->activated ? self->look.back : self->look.idle, line = self->look.line;
        const double shade     = self->look.shade;
        OpenGL::render_begin(target);
        self->prepare(target.scale);
        GL_CALL(glBindFramebuffer(GL_FRAMEBUFFER, target.fb));
        auto& p = self->look.program;
        p.use(wf::TEXTURE_TYPE_RGBA);
        p.attrib_pointer("position", 2, 0, at);
        p.attrib_pointer("uv_in", 2, 0, uv);
        p.uniformMatrix4f("mvp", target.get_orthographic_projection());
        p.uniform2f("half_size", f.width / 2.0f, f.height / 2.0f);
        p.uniform1f("corner", free_ ? (int)self->look.corner : 0);
        p.uniform1f("dot_size", 1.0f / target.scale);
        p.uniform1f("reach", REACH);
        p.uniform1f("shade", free_ ? shade * (view->activated ? 1.0 : 0.6) : 0);
        p.uniform4f("back", {back.r, back.g, back.b, 1.0});
        p.uniform4f("line", {line.r, line.g, line.b, free_ ? line.a : 0.0});
        GL_CALL(glEnable(GL_BLEND));
        GL_CALL(glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA));
        for (const auto& part : region)
        {
            target.logic_scissor(wlr_box_from_pixman_box(part));
            GL_CALL(glDrawArrays(GL_TRIANGLE_FAN, 0, 4));
        }

        p.deactivate();
        for (const auto& part : region)
        {
            target.logic_scissor(wlr_box_from_pixman_box(part));
            if (self->title_box.width)
            {
                OpenGL::render_transformed_texture(self->title.tex, self->title_box, target.get_orthographic_projection(), glm::vec4(1.0f), OpenGL::TEXTURE_TRANSFORM_INVERT_Y);
            }

            if (self->keys_box.width)
            {
                OpenGL::render_transformed_texture(self->keys.tex, self->keys_box, target.get_orthographic_projection(), glm::vec4(1.0f), OpenGL::TEXTURE_TRANSFORM_INVERT_Y);
            }
        }

        OpenGL::render_end();
    }
};

void frame_node_t::gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push_damage, wf::output_t*)
{
    instances.push_back(std::make_unique<frame_instance_t>(this, push_damage));
}

/* Hangs on a window for as long as it has our frame. */
class frame_t : public wf::custom_data_t
{
    wayfire_toplevel_view view;
    wf::signal::connection_t<wf::view_activated_state_signal> on_active = [=] (auto) { node->again(); };
    wf::signal::connection_t<wf::view_title_changed_signal> on_title    = [=] (auto) { node->again(); };
    wf::signal::connection_t<wf::view_geometry_changed_signal> on_size  = [=] (auto) { node->resize(); };
    wf::signal::connection_t<wf::view_tiled_signal> on_tiled = [=] (auto) { node->resize(); };
    wf::signal::connection_t<wf::view_parent_changed_signal> on_parent = [=] (auto) { node->again(); };
    wf::signal::connection_t<wf::view_fullscreen_signal> on_full = [=] (auto) { node->resize(); };

  public:
    std::shared_ptr<frame_node_t> node;

    frame_t(wayfire_toplevel_view view, look_t& look) : view(view)
    {
        node = std::make_shared<frame_node_t>(view, look);
        wf::scene::add_back(view->get_surface_root_node(), node);
        view->connect(&on_active);
        view->connect(&on_title);
        view->connect(&on_size);
        view->connect(&on_tiled);
        view->connect(&on_full);
        view->connect(&on_parent);
    }

    ~frame_t()
    {
        wf::scene::remove_child(node);
    }
};
}

class ashref_frame_t : public wf::plugin_interface_t
{
    look_t look;

    static bool wanted(wayfire_toplevel_view view)
    {
        return view && view->should_be_decorated();
    }

    void put_on(wayfire_toplevel_view view)
    {
        auto window = view->toplevel();
        window->store_data(std::make_unique<frame_t>(view, look));
        auto& state   = window->pending();
        state.margins = frame_node_t::margins(state);
        if (frame_node_t::is_free(state))
        {
            state.geometry = wf::expand_geometry_by_margins(state.geometry, state.margins);
            if (view->get_output())
            {
                state.geometry = wf::clamp(state.geometry, view->get_output()->workarea->get_workarea());
            }
        }
    }

    void take_off(wayfire_toplevel_view view)
    {
        auto window = view->toplevel();
        auto& state = window->pending();
        window->erase_data<frame_t>();
        if (frame_node_t::is_free(state))
        {
            state.geometry = wf::shrink_geometry_by_margins(state.geometry, state.margins);
        }

        state.margins = {0, 0, 0, 0};
    }

    void look_at(wayfire_toplevel_view view)
    {
        const bool has = view->toplevel()->get_data<frame_t>() != nullptr;
        if (wanted(view) == has)
        {
            return;
        }

        has ? take_off(view) : put_on(view);
        if (view->is_mapped())
        {
            wf::get_core().tx_manager->schedule_object(view->toplevel());
        }
    }

    wf::signal::connection_t<wf::txn::new_transaction_signal> on_transaction = [=] (wf::txn::new_transaction_signal *ev)
    {
        for (const auto& object : ev->tx->get_objects())
        {
            auto window = std::dynamic_pointer_cast<wf::toplevel_t>(object);
            if (!window)
            {
                continue;
            }

            if (window->get_data<frame_t>())
            {
                window->pending().margins = frame_node_t::margins(window->pending());
            } else if (!window->current().mapped && window->pending().mapped)
            {
                auto view = wf::find_view_for_toplevel(window);
                if (wanted(view))
                {
                    put_on(view);
                }
            }
        }
    };

    wf::signal::connection_t<wf::view_decoration_state_updated_signal> on_wish = [=] (wf::view_decoration_state_updated_signal *ev)
    {
        look_at(ev->view);
    };

    void all_again()
    {
        for (auto& view : wf::get_core().get_all_views())
        {
            auto window = wf::toplevel_cast(view);
            if (auto frame = window ? window->toplevel()->get_data<frame_t>() : nullptr)
            {
                frame->node->again();
            }
        }
    }

  public:
    void init() override
    {
        OpenGL::render_begin();
        look.program.set_simple(OpenGL::compile_program(vertex, fragment));
        OpenGL::render_end();
        auto changed = [=] { all_again(); };
        look.back.set_callback(changed);
        look.idle.set_callback(changed);
        look.text.set_callback(changed);
        look.line.set_callback(changed);
        look.font.set_callback(changed);
        look.controls.set_callback(changed);
        look.corner.set_callback(changed);
        look.key.set_callback(changed);
        look.shade.set_callback(changed);
        wf::get_core().connect(&on_wish);
        wf::get_core().tx_manager->connect(&on_transaction);
        for (auto& view : wf::get_core().get_all_views())
        {
            if (auto window = wf::toplevel_cast(view))
            {
                look_at(window);
            }
        }
    }

    void fini() override
    {
        for (auto& view : wf::get_core().get_all_views())
        {
            auto window = wf::toplevel_cast(view);
            if (window && window->toplevel()->get_data<frame_t>())
            {
                take_off(window);
                wf::get_core().tx_manager->schedule_object(window->toplevel());
            }
        }

        OpenGL::render_begin();
        look.program.free_resources();
        OpenGL::render_end();
    }
};

DECLARE_WAYFIRE_PLUGIN(ashref_frame_t);
