/* Ashref OS: what Wayfire's overview of all windows ("scale") leaves out.
 *
 * Every window carries its name and a button that closes it. A press beside the windows brings them all back to where they were:
 * "scale" itself does nothing there. And when there is no window at all the desktop says so, instead of nothing happening.
 *
 * The windows are spread out and brought back by "scale"; this plugin only adds to it and calls it. Its own drawing of names is
 * switched off (ashref.core.wfconfig): that one draws the screen again for as long as the overview is open, also when nothing moves.
 *
 * It also tells the shell when somebody begins to use the computer and when they have stopped, so that the processor can be quick just then
 * (ashref.shell.extras). Nothing is said about what is pressed or where.
 */
#include <algorithm>
#include <cmath>
#include <linux/input-event-codes.h>
#include <map>
#include <memory>
#include <wayfire/bindings-repository.hpp>
#include <wayfire/core.hpp>
#include <wayfire/opengl.hpp>
#include <wayfire/option-wrapper.hpp>
#include <wayfire/output.hpp>
#include <wayfire/per-output-plugin.hpp>
#include <wayfire/plugin.hpp>
#include <wayfire/plugins/common/cairo-util.hpp>
#include <wayfire/plugins/common/shared-core-data.hpp>
#include <wayfire/plugins/common/util.hpp>
#include <wayfire/plugins/ipc/ipc-method-repository.hpp>
#include <wayfire/plugins/scale-signal.hpp>
#include <wayfire/render-manager.hpp>
#include <wayfire/scene-operations.hpp>
#include <wayfire/scene-render.hpp>
#include <wayfire/seat.hpp>
#include <wayfire/signal-definitions.hpp>
#include <wayfire/signal-provider.hpp>
#include <wayfire/toplevel-view.hpp>
#include <wayfire/util.hpp>
#include <wayfire/util/duration.hpp>
#include <wayfire/view-helpers.hpp>
#include <wayfire/view-transform.hpp>
#include <wayfire/window-manager.hpp>
#include <wayfire/nonstd/wlroots-full.hpp>

namespace
{
constexpr int HIGH = 32;                       /* the label, in logical pixels */
constexpr int CROSS = 32;                      /* the part of it at the end that closes the window */
constexpr int LEAST = 74;

struct look_t
{
    wf::option_wrapper_t<wf::color_t> back{"ashref-overview/back"};
    wf::option_wrapper_t<wf::color_t> text{"ashref-overview/text"};
    wf::option_wrapper_t<std::string> font{"ashref-overview/font"};
    wf::option_wrapper_t<wf::color_t> ring{"ashref-overview/ring"};
};

/* The label on one window: its name, and a cross. */
class label_node_t : public wf::scene::node_t
{
  public:
    wayfire_toplevel_view view;
    look_t& look;
    wf::simple_texture_t picture;
    wf::geometry_t box{0, 0, 0, 0};
    float opacity = 0;
    bool hot = false;                          /* the pointer is on the cross */

    label_node_t(wayfire_toplevel_view view, look_t& look) : node_t(false), view(view), look(look)
    {
        view->connect(&on_title);
    }

    std::string stringify() const override
    {
        return "ashref-overview-label";
    }

    wf::geometry_t get_bounding_box() override
    {
        return box;
    }

    void gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push_damage, wf::output_t *shown_on) override;

    bool on_cross(wf::pointf_t at) const
    {
        return (box & at) && (at.x >= box.x + box.width - CROSS);
    }

    void damage(wf::region_t where)
    {
        wf::scene::node_damage_signal ev;
        ev.region = where;
        emit(&ev);
    }

    /* Follow the window. Nothing is drawn again unless something is different. */
    void follow(float scale, float shown, bool pointed)
    {
        auto moved = view->get_transformed_node()->get_transformer<wf::scene::view_2d_transformer_t>("scale");
        if (!moved)
        {
            return;
        }

        auto window = wf::get_bbox_for_node(moved, view->get_geometry());
        int room    = std::max(LEAST, window.width - 24);
        bool again  = stale || (scale != drawn_scale) || (pointed != hot) || (room < box.width) || (shortened && (room != drawn_room));
        hot = pointed;
        if (again)
        {
            draw(scale, room);
        }

        wf::geometry_t now{window.x + (window.width - wide) / 2, window.y - HIGH / 2, wide, HIGH};
        if (again || (now != box) || (shown != opacity))
        {
            wf::region_t both{box};
            both   |= now;
            box     = now;
            opacity = shown;
            damage(both);
        }
    }

  private:
    bool stale = true, shortened = false;
    float drawn_scale = 0;
    int drawn_room    = 0, wide = LEAST;

    wf::signal::connection_t<wf::view_title_changed_signal> on_title = [=] (wf::view_title_changed_signal*)
    {
        stale = true;
        if (view->get_output())
        {
            view->get_output()->render->schedule_redraw();
        }
    };

    static void paint(cairo_t *cr, wf::color_t c, double alpha)
    {
        cairo_set_source_rgba(cr, c.r, c.g, c.b, alpha);
    }

    void draw(float scale, int room)
    {
        stale = false;
        drawn_scale = scale;
        drawn_room  = room;

        auto probe  = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, 1, 1);
        auto cr     = cairo_create(probe);
        auto layout = pango_cairo_create_layout(cr);
        auto font   = pango_font_description_from_string((std::string(look.font) + " Bold").c_str());
        pango_font_description_set_absolute_size(font, 13 * PANGO_SCALE);
        pango_layout_set_font_description(layout, font);
        pango_font_description_free(font);
        auto name = view->get_title();
        pango_layout_set_text(layout, name.empty() ? view->get_app_id().c_str() : name.c_str(), -1);
        pango_layout_set_single_paragraph_mode(layout, true);
        int w, h;
        const int beside = 14 + CROSS;
        const int most   = std::min(room, 420);
        pango_layout_get_pixel_size(layout, &w, &h);
        shortened = w + beside > most;
        if (shortened)
        {
            pango_layout_set_ellipsize(layout, PANGO_ELLIPSIZE_END);
            pango_layout_set_width(layout, std::max(0, most - beside) * PANGO_SCALE);
            pango_layout_get_pixel_size(layout, &w, &h);
        }

        wide = std::clamp(w + beside, LEAST, std::max(LEAST, most));
        cairo_destroy(cr);
        cairo_surface_destroy(probe);

        auto sheet = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, std::ceil(wide * scale), std::ceil(HIGH * scale));
        cr = cairo_create(sheet);
        cairo_scale(cr, scale, scale);
        const double r = HIGH / 2.0 - 1;
        cairo_arc(cr, 1 + r, HIGH / 2.0, r, M_PI / 2, 3 * M_PI / 2);
        cairo_arc(cr, wide - 1 - r, HIGH / 2.0, r, -M_PI / 2, M_PI / 2);
        cairo_close_path(cr);
        wf::color_t back = look.back, text = look.text;
        paint(cr, back, back.a);
        cairo_fill_preserve(cr);
        paint(cr, text, 0.16);
        cairo_set_line_width(cr, 1);
        cairo_stroke(cr);

        paint(cr, text, 1);
        cairo_move_to(cr, 14, (HIGH - h) / 2.0);
        pango_cairo_update_layout(cr, layout);
        pango_cairo_show_layout(cr, layout);
        g_object_unref(layout);

        const double x = wide - CROSS / 2.0, y = HIGH / 2.0;
        cairo_arc(cr, x, y, 10, 0, 2 * M_PI);
        if (hot)
        {
            cairo_set_source_rgba(cr, 0.86, 0.20, 0.22, 1);
        } else
        {
            paint(cr, text, 0.12);
        }

        cairo_fill(cr);
        if (hot)
        {
            cairo_set_source_rgba(cr, 1, 1, 1, 1);
        } else
        {
            paint(cr, text, 1);
        }

        cairo_set_line_width(cr, 1.8);
        cairo_set_line_cap(cr, CAIRO_LINE_CAP_ROUND);
        for (int side : {-1, 1})
        {
            cairo_move_to(cr, x - 3.5, y - 3.5 * side);
            cairo_line_to(cr, x + 3.5, y + 3.5 * side);
        }

        cairo_stroke(cr);
        cairo_destroy(cr);
        cairo_surface_flush(sheet);
        OpenGL::render_begin();
        cairo_surface_upload_to_texture(sheet, picture);
        OpenGL::render_end();
        cairo_surface_destroy(sheet);
    }
};

class label_instance_t : public wf::scene::render_instance_t
{
    std::shared_ptr<label_node_t> self;
    wf::scene::damage_callback push;
    wf::signal::connection_t<wf::scene::node_damage_signal> on_damage = [=] (wf::scene::node_damage_signal *ev)
    {
        push(ev->region);
    };

  public:
    label_instance_t(label_node_t *node, wf::scene::damage_callback push) : push(push)
    {
        self = std::dynamic_pointer_cast<label_node_t>(node->shared_from_this());
        self->connect(&on_damage);
    }

    void schedule_instructions(std::vector<wf::scene::render_instruction_t>& instructions, const wf::render_target_t& target, wf::region_t& damage) override
    {
        if ((self->picture.tex != (GLuint)-1) && (self->opacity > 0))
        {
            instructions.push_back({.instance = this, .target = target, .damage = damage & self->get_bounding_box()});
        }
    }

    void render(const wf::render_target_t& target, const wf::region_t& region) override
    {
        const float a = self->opacity;
        OpenGL::render_begin(target);
        for (const auto& part : region)
        {
            target.logic_scissor(wlr_box_from_pixman_box(part));
            OpenGL::render_transformed_texture(self->picture.tex, self->box, target.get_orthographic_projection(), {1.0f, 1.0f, 1.0f, a}, OpenGL::TEXTURE_TRANSFORM_INVERT_Y);
        }

        OpenGL::render_end();
    }
};

void label_node_t::gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push_damage, wf::output_t*)
{
    instances.push_back(std::make_unique<label_instance_t>(this, push_damage));
}
}

namespace
{
const char *ring_vertex = R"(
#version 100
attribute highp vec2 position;
attribute highp vec2 uv_in;
varying highp vec2 at;
uniform mat4 mvp;
void main() {
    gl_Position = mvp * vec4(position, 0.0, 1.0);
    at = uv_in;
})";

/* a line of the given width round a box with round corners, soft by one dot at both sides */
const char *ring_fragment = R"(
#version 100
precision highp float;
varying highp vec2 at;
uniform vec2 half_size;
uniform float corner;
uniform float line;
uniform float dot_size;
uniform vec4 color;
void main() {
    vec2 d = abs(at) - (half_size - vec2(corner));
    float away = length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - corner;
    float inside = clamp(-away / dot_size + 0.5, 0.0, 1.0) * clamp((away + line) / dot_size + 0.5, 0.0, 1.0);
    gl_FragColor = color * inside;
})";

/* A line round the window under the pointer: this is the one a press brings back. */
class ring_node_t : public wf::scene::node_t
{
  public:
    static constexpr int LINE = 4, GAP = 3;
    wf::geometry_t box{0, 0, 0, 0};
    wf::color_t color{0, 0, 0, 0};
    float opacity = 0, corner = 12;
    OpenGL::program_t program;

    ring_node_t() : node_t(false)
    {
        OpenGL::render_begin();
        program.set_simple(OpenGL::compile_program(ring_vertex, ring_fragment));
        OpenGL::render_end();
    }

    ~ring_node_t()
    {
        OpenGL::render_begin();
        program.free_resources();
        OpenGL::render_end();
    }

    std::string stringify() const override
    {
        return "ashref-overview-ring";
    }

    wf::geometry_t get_bounding_box() override
    {
        return box;
    }

    void show(wf::geometry_t window, float shown, float round)
    {
        const int out = LINE + GAP;
        wf::geometry_t now{window.x - out, window.y - out, window.width + 2 * out, window.height + 2 * out};
        if ((now == box) && (shown == opacity))
        {
            return;
        }

        wf::scene::node_damage_signal ev;
        ev.region |= box;
        ev.region |= now;
        box     = now;
        opacity = shown;
        corner  = round + out;
        emit(&ev);
    }

    void gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push, wf::output_t *shown_on) override;
};

class ring_instance_t : public wf::scene::render_instance_t
{
    std::shared_ptr<ring_node_t> self;
    wf::scene::damage_callback push;
    wf::signal::connection_t<wf::scene::node_damage_signal> on_damage = [=] (wf::scene::node_damage_signal *ev)
    {
        push(ev->region);
    };

  public:
    ring_instance_t(ring_node_t *node, wf::scene::damage_callback push) : push(push)
    {
        self = std::dynamic_pointer_cast<ring_node_t>(node->shared_from_this());
        self->connect(&on_damage);
    }

    void schedule_instructions(std::vector<wf::scene::render_instruction_t>& instructions, const wf::render_target_t& target, wf::region_t& damage) override
    {
        if (self->opacity > 0)
        {
            instructions.push_back({.instance = this, .target = target, .damage = damage & self->get_bounding_box()});
        }
    }

    void render(const wf::render_target_t& target, const wf::region_t& region) override
    {
        const auto b = self->box;
        const float w = b.width / 2.0f, h = b.height / 2.0f, a = self->opacity * self->color.a;
        const float at[] = {1.0f * b.x, 1.0f * b.y, 1.0f * b.x + b.width, 1.0f * b.y, 1.0f * b.x + b.width, 1.0f * b.y + b.height, 1.0f * b.x, 1.0f * b.y + b.height};
        const float uv[] = {-w, -h, w, -h, w, h, -w, h};
        OpenGL::render_begin(target);
        auto& p = self->program;
        p.use(wf::TEXTURE_TYPE_RGBA);
        p.attrib_pointer("position", 2, 0, at);
        p.attrib_pointer("uv_in", 2, 0, uv);
        p.uniformMatrix4f("mvp", target.get_orthographic_projection());
        p.uniform2f("half_size", w, h);
        p.uniform1f("corner", self->corner);
        p.uniform1f("line", ring_node_t::LINE);
        p.uniform1f("dot_size", 1.0f / target.scale);
        p.uniform4f("color", {self->color.r * a, self->color.g * a, self->color.b * a, a});
        GL_CALL(glEnable(GL_BLEND));
        GL_CALL(glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA));
        for (const auto& part : region)
        {
            target.logic_scissor(wlr_box_from_pixman_box(part));
            GL_CALL(glDrawArrays(GL_TRIANGLE_FAN, 0, 4));
        }

        p.deactivate();
        OpenGL::render_end();
    }
};

void ring_node_t::gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push, wf::output_t*)
{
    instances.push_back(std::make_unique<ring_instance_t>(this, push));
}
}

/* The labels of one screen. */
class ashref_labels_t : public wf::per_output_plugin_instance_t
{
    std::map<wayfire_toplevel_view, std::shared_ptr<label_node_t>> labels;
    wf::option_wrapper_t<wf::animation_description_t> length{"ashref-overview/fade"};
    wf::animation::simple_animation_t shown{length};
    bool hooked = false;
    std::shared_ptr<ring_node_t> ring;
    wayfire_toplevel_view lit = nullptr;       /* the window the pointer is on */
    wf::animation::simple_animation_t bright{length};

    wayfire_toplevel_view window_at(wf::pointf_t at)
    {
        if (!output->is_plugin_active("scale"))
        {
            return nullptr;
        }

        for (auto& [view, label] : labels)
        {
            auto moved = view->get_transformed_node()->get_transformer("scale");
            if (moved && ((wf::get_bbox_for_node(moved, view->get_geometry()) & at) || (label->get_bounding_box() & at)))
            {
                return view;
            }
        }

        return nullptr;
    }

    void ring_follow(wf::pointf_t at)
    {
        auto now = window_at(at);
        if (now != lit)
        {
            if (now)
            {
                lit = now;
                bright.animate(0, 1);
            } else if (bright.end != 0)
            {
                bright.animate(0);             /* the line goes out where it is */
            }
        } else if (now && (bright.end != 1))
        {
            bright.animate(1);
        }

        auto moved = lit ? lit->get_transformed_node()->get_transformer<wf::scene::view_2d_transformer_t>("scale") : nullptr;
        if (!ring && moved && now)
        {
            ring = std::make_shared<ring_node_t>();
            wf::scene::add_back(output->node_for_layer(wf::scene::layer::WORKSPACE), ring);     /* the names lie above it */
        }

        if (ring && moved)
        {
            ring->color = look.ring;
            ring->show(wf::get_bbox_for_node(moved, lit->get_geometry()), (double)bright * (double)shown, 14 * moved->scale_x);
        }
    }

    wf::signal::connection_t<scale_transformer_added_signal> on_added = [=] (scale_transformer_added_signal *ev)
    {
        auto view = ev->view;
        if (view->parent || labels.count(view))
        {
            return;                            /* a dialog goes with its window */
        }

        auto moved  = view->get_transformed_node()->get_transformer("scale");
        auto parent = moved ? std::dynamic_pointer_cast<wf::scene::floating_inner_node_t>(moved->parent()->shared_from_this()) : nullptr;
        if (!parent)
        {
            return;
        }

        if (labels.empty() || (shown.end == 0))
        {
            shown.animate(labels.empty() ? 0 : (double)shown, 1);
        }

        auto label = std::make_shared<label_node_t>(view, look);
        labels[view] = label;
        wf::scene::add_front(parent, label);
        if (!hooked)
        {
            /* after "scale" has moved the windows for this picture, and before it is known what has to be drawn */
            hooked = true;
            output->render->add_effect(&on_frame, wf::OUTPUT_EFFECT_DAMAGE);
        }

        output->render->schedule_redraw();
    };

    wf::signal::connection_t<scale_transformer_removed_signal> on_removed = [=] (scale_transformer_removed_signal *ev)
    {
        if (ev->view == lit)
        {
            lit = nullptr;
        }

        auto it = labels.find(ev->view);
        if (it != labels.end())
        {
            wf::scene::remove_child(it->second);
            labels.erase(it);
        }

        if (labels.empty())
        {
            unhook();
        }
    };

    wf::signal::connection_t<scale_end_signal> on_end = [=] (scale_end_signal*)
    {
        shown.animate(0);
        output->render->schedule_redraw();
    };

    wf::effect_hook_t on_frame = [=] ()
    {
        auto at = pointer();
        for (auto& [view, label] : labels)
        {
            label->follow(output->handle->scale, (double)shown, output->is_plugin_active("scale") && label->on_cross(at));
        }

        ring_follow(at);
        if (shown.running() || bright.running())
        {
            output->render->schedule_redraw();
        }
    };

    void unhook()
    {
        if (hooked)
        {
            output->render->rem_effect(&on_frame);
            hooked = false;
        }

        if (ring)
        {
            wf::scene::remove_child(ring);
            ring.reset();
        }

        lit = nullptr;
    }

  public:
    look_t look;

    wf::pointf_t local(wf::pointf_t at)
    {
        auto from = output->get_layout_geometry();
        return {at.x - from.x, at.y - from.y};
    }

    wf::pointf_t pointer()
    {
        return local(wf::get_core().get_cursor_position());
    }

    label_node_t *under(wf::pointf_t at)
    {
        for (auto& [view, label] : labels)
        {
            if (label->get_bounding_box() & at)
            {
                return label.get();
            }
        }

        return nullptr;
    }

    /* The cross lights up under the pointer: one more picture when it is entered or left, none otherwise. */
    void pointed()
    {
        auto at = pointer();
        auto on = window_at(at);
        if ((on != lit) || (on && (bright.end != 1)))
        {
            output->render->schedule_redraw();
            return;
        }

        for (auto& [view, label] : labels)
        {
            if (label->on_cross(at) != label->hot)
            {
                output->render->schedule_redraw();
                return;
            }
        }
    }

    void init() override
    {
        output->connect(&on_added);
        output->connect(&on_removed);
        output->connect(&on_end);
    }

    void fini() override
    {
        on_added.disconnect();
        on_removed.disconnect();
        on_end.disconnect();
        unhook();
        for (auto& [view, label] : labels)
        {
            wf::scene::remove_child(label);
        }

        labels.clear();
    }
};

/* Whether a hand is at the computer: said once when it comes, and once when nothing has been touched for a while. The same for a hand that does
   something there and then: it presses, pulls or scrolls. To move the pointer or to write is not that much work. */
class in_use_t
{
    static constexpr int AWAY = 4000, DONE = 900, PAUSE = 2500;          /* ms */
    wf::shared_data::ref_ptr_t<wf::ipc::method_repository_t> methods;
    std::vector<wf::ipc::client_interface_t*> told;
    wf::wl_timer<false> timer, work_timer, type_timer;
    uint32_t last = 0, last_work = 0, last_key = 0;
    bool used = false, busy = false, held = false, types = false;

    void tell()
    {
        for (auto client : told)
        {
            client->send_json({{"event", "ashref-in-use"}, {"used", used}, {"busy", busy}, {"types", types}});
        }
    }

    void wait(int ms)
    {
        timer.set_timeout(ms, [=] ()
        {
            int gone = wf::get_current_time() - last;
            if (gone < AWAY)
            {
                wait(std::max(50, AWAY - gone));
                return;
            }

            used = false;
            tell();
        });
    }

    void touched()
    {
        if (told.empty())
        {
            return;
        }

        last = wf::get_current_time();
        if (!used)
        {
            used = true;
            tell();
            wait(AWAY);
        }
    }

    void wait_work(int ms)
    {
        work_timer.set_timeout(ms, [=] ()
        {
            int gone = wf::get_current_time() - last_work;
            if (gone < DONE)
            {
                wait_work(std::max(50, DONE - gone));
                return;
            }

            busy = false;
            tell();
        });
    }

    void works()
    {
        touched();
        if (told.empty())
        {
            return;
        }

        last_work = wf::get_current_time();
        if (!busy)
        {
            busy = true;
            tell();
            wait_work(DONE);
        }
    }

    void wait_type(int ms)
    {
        type_timer.set_timeout(ms, [=] ()
        {
            int gone = wf::get_current_time() - last_key;
            if (gone < PAUSE)
            {
                wait_type(std::max(50, PAUSE - gone));
                return;
            }

            types = false;
            tell();
        });
    }

    /* Somebody writes. Which keys they are is nobody's business and is not told. */
    void typed()
    {
        touched();
        if (told.empty())
        {
            return;
        }

        last_key = wf::get_current_time();
        if (!types)
        {
            types = true;
            tell();
            wait_type(PAUSE);
        }
    }

    void moved()
    {
        held ? works() : touched();
    }

    template<class Event>
    using heard_t = wf::signal::connection_t<wf::input_event_signal<Event>>;
    heard_t<wlr_pointer_motion_event> move   = [=] (auto) { moved(); };
    heard_t<wlr_pointer_motion_absolute_event> move_to = [=] (auto) { moved(); };
    heard_t<wlr_pointer_button_event> button = [=] (auto ev)
    {
        held = ev->event->state == WL_POINTER_BUTTON_STATE_PRESSED;
        works();
    };
    heard_t<wlr_pointer_axis_event> wheel    = [=] (auto) { works(); };
    heard_t<wlr_keyboard_key_event> key      = [=] (auto) { typed(); };
    heard_t<wlr_touch_down_event> finger     = [=] (auto) { works(); };
    heard_t<wlr_touch_motion_event> finger_moves = [=] (auto) { works(); };
    wf::signal::connection_t<wf::ipc::client_disconnected_signal> gone = [=] (wf::ipc::client_disconnected_signal *ev)
    {
        told.erase(std::remove(told.begin(), told.end(), ev->client), told.end());
    };

  public:
    in_use_t()
    {
        methods->register_method("ashref/in-use", [=] (nlohmann::json, wf::ipc::client_interface_t *client)
        {
            if (std::find(told.begin(), told.end(), client) == told.end())
            {
                told.push_back(client);
            }

            return wf::ipc::json_ok();
        });
        methods->connect(&gone);
        wf::get_core().connect(&move);
        wf::get_core().connect(&move_to);
        wf::get_core().connect(&button);
        wf::get_core().connect(&wheel);
        wf::get_core().connect(&key);
        wf::get_core().connect(&finger);
        wf::get_core().connect(&finger_moves);
    }

    ~in_use_t()
    {
        methods->unregister_method("ashref/in-use");
    }
};

class ashref_overview_t : public wf::plugin_interface_t, public wf::per_output_tracker_mixin_t<ashref_labels_t>
{
    wf::shared_data::ref_ptr_t<wf::ipc::method_repository_t> others;
    wf::option_wrapper_t<wf::activatorbinding_t> key{"ashref-overview/toggle"};
    wf::wl_idle_call later;

    std::unique_ptr<in_use_t> in_use;

    enum class what_t { NOTHING, CLOSE, CHOOSE, BACK, KEEP };
    what_t what = what_t::NOTHING;             /* what the press that is going on is for */
    wf::pointf_t from{0, 0};
    std::weak_ptr<wf::view_interface_t> window;

    ashref_labels_t *here(wf::output_t *output)
    {
        auto it = output ? output_instance.find(output) : output_instance.end();
        return (it != output_instance.end()) && output->is_plugin_active("scale") ? it->second.get() : nullptr;
    }

    void toggle(wf::output_t *output)
    {
        others->call_method("scale/toggle", {{"output_id", output->get_id()}});
    }

    /* All windows of this workspace side by side, or back to where they were. */
    bool show(wf::output_t *output, bool wanted)
    {
        if (!output || (output->is_plugin_active("scale") == wanted))
        {
            return false;
        }

        toggle(output);
        /* A full-screen lock or another overview may be in the way; only an empty workspace is worth a word. */
        if (wanted && !output->is_plugin_active("scale") && output->can_activate_plugin(wf::CAPABILITY_MANAGE_DESKTOP) &&
            output->wset()->get_views(wf::WSET_MAPPED_ONLY | wf::WSET_CURRENT_WORKSPACE).empty())
        {
            wf::get_core().run("busctl --user call org.ashrefos.Shell /org/ashrefos/Shell org.ashrefos.Shell Do s nothing-open");
        }

        return true;
    }

    wf::activator_callback on_key = [=] (const wf::activator_data_t&)
    {
        auto output = wf::get_core().seat->get_active_output();
        return output && show(output, !output->is_plugin_active("scale"));
    };

    /* Returns whether "scale" is not to hear of it. */
    bool pressed(wf::pointf_t at)
    {
        what = what_t::NOTHING;
        auto output = wf::get_core().output_layout->get_output_at(at.x, at.y);
        auto labels = here(output);
        auto hit    = labels ? wf::get_core().scene()->find_node_at(at) : std::nullopt;
        if (!labels || (hit && wf::node_to_view(hit->node.get())))
        {
            return false;                      /* the overview covers the windows: a view found there is a bar or a menu above it */
        }

        from = at;
        if (auto label = labels->under(labels->local(at)))
        {
            window = label->view->weak_from_this();
            what   = label->on_cross(labels->local(at)) ? what_t::CLOSE : what_t::CHOOSE;
            return true;
        }

        what = wf::find_output_view_at(output, labels->local(at)) ? what_t::NOTHING : what_t::BACK;
        return false;
    }

    bool released(wf::pointf_t at)
    {
        auto was = what;
        what = what_t::NOTHING;
        bool ours   = (was == what_t::CLOSE) || (was == what_t::CHOOSE);
        auto output = wf::get_core().output_layout->get_output_at(at.x, at.y);
        if (!here(output) || (std::hypot(at.x - from.x, at.y - from.y) > 12))
        {
            return ours;
        }

        if (was == what_t::CLOSE)
        {
            if (auto view = window.lock())
            {
                view->close();
            }
        } else if ((was == what_t::CHOOSE) || (was == what_t::BACK))
        {
            /* once "scale" has seen the end of this press */
            auto chosen = (was == what_t::CHOOSE) ? window : std::weak_ptr<wf::view_interface_t>{};
            auto id     = output->get_id();
            later.run_once([=] ()
            {
                for (auto& o : wf::get_core().output_layout->get_outputs())
                {
                    if (o->get_id() == id)
                    {
                        show(o, false);
                    }
                }

                auto view = chosen.lock();
                if (auto top = view ? wf::toplevel_cast(wayfire_view{view.get()}) : nullptr)
                {
                    wf::get_core().default_wm->focus_request(top);
                }
            });
        }

        return ours;
    }

    template<class event_t>
    static void swallow(wf::input_event_signal<event_t> *ev)
    {
        ev->mode = wf::input_event_processing_mode_t::IGNORE;
    }

    wf::signal::connection_t<wf::input_event_signal<wlr_pointer_button_event>> on_button = [=] (wf::input_event_signal<wlr_pointer_button_event> *ev)
    {
        if (ev->event->button != BTN_LEFT)
        {
            return;
        }

        auto at = wf::get_core().get_cursor_position();
        if (((int)ev->event->state == (int)WLR_BUTTON_PRESSED) ? pressed(at) : released(at))
        {
            swallow(ev);
        }
    };

    wf::signal::connection_t<wf::post_input_event_signal<wlr_pointer_motion_event>> on_motion = [=] (auto)
    {
        moved();
    };

    wf::signal::connection_t<wf::post_input_event_signal<wlr_pointer_motion_absolute_event>> on_absolute = [=] (auto)
    {
        moved();
    };

    void moved()
    {
        auto at = wf::get_core().get_cursor_position();
        if (auto labels = here(wf::get_core().output_layout->get_output_at(at.x, at.y)))
        {
            labels->pointed();
        }
    }

    int finger = -1;
    wf::pointf_t touched{0, 0};
    wf::pointf_t place(wlr_touch *touch, double x, double y)
    {
        wf::pointf_t at;
        wlr_cursor_absolute_to_layout_coords(wf::get_core().get_wlr_cursor(), &touch->base, x, y, &at.x, &at.y);
        return at;
    }

    wf::signal::connection_t<wf::input_event_signal<wlr_touch_down_event>> on_down = [=] (wf::input_event_signal<wlr_touch_down_event> *ev)
    {
        if (finger >= 0)
        {
            what = what_t::NOTHING;            /* a second finger: this is a gesture */
            return;
        }

        touched = place(ev->event->touch, ev->event->x, ev->event->y);
        if (pressed(touched))
        {
            swallow(ev);
        }

        finger = (what == what_t::NOTHING) ? -1 : ev->event->touch_id;
    };

    wf::signal::connection_t<wf::input_event_signal<wlr_touch_motion_event>> on_slide = [=] (wf::input_event_signal<wlr_touch_motion_event> *ev)
    {
        if (ev->event->touch_id == finger)
        {
            touched = place(ev->event->touch, ev->event->x, ev->event->y);
            if ((what == what_t::CLOSE) || (what == what_t::CHOOSE))
            {
                swallow(ev);
            }
        }
    };

    wf::signal::connection_t<wf::input_event_signal<wlr_touch_up_event>> on_up = [=] (wf::input_event_signal<wlr_touch_up_event> *ev)
    {
        if (ev->event->touch_id == finger)
        {
            finger = -1;
            if (released(touched))
            {
                swallow(ev);
            }
        }
    };

    /* Any program of the user can send anything here, and nobody above catches what the reader of it throws: that would end the session. */
    static bool is_wanted(const nlohmann::json& data)
    {
        return !data.is_object() || !data.contains("wanted") || !data["wanted"].is_boolean() || data["wanted"].get<bool>();
    }

  public:
    void init() override
    {
        init_output_tracking();
        in_use = std::make_unique<in_use_t>();
        wf::get_core().bindings->add_activator(key, &on_key);
        others->register_method("ashref-overview/show", [=] (nlohmann::json data)
        {
            show(wf::get_core().seat->get_active_output(), is_wanted(data));
            return wf::ipc::json_ok();
        });
        wf::get_core().connect(&on_button);
        wf::get_core().connect(&on_motion);
        wf::get_core().connect(&on_absolute);
        wf::get_core().connect(&on_down);
        wf::get_core().connect(&on_slide);
        wf::get_core().connect(&on_up);
    }

    void fini() override
    {
        in_use.reset();
        others->unregister_method("ashref-overview/show");
        wf::get_core().bindings->rem_binding(&on_key);
        fini_output_tracking();
    }
};

DECLARE_WAYFIRE_PLUGIN(ashref_overview_t);
