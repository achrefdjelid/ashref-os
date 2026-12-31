/* Ashref OS: the wallpaper is there from the first picture on.
 *
 * Between the start of the compositor and the moment in which the desktop has read its wallpaper there is a second in which nothing but
 * the plain colour of the template was on the screen: hardly seen in a dark grey one, a flash of orange or white in others. The desktop
 * leaves the wallpaper ready in the size of the screen (ashref.core.dawn), this plugin puts it under everything, and the desktop takes
 * it away as soon as its own is on the screen ("ashref-dawn/over"). Without a prepared picture nothing is different from before.
 *
 * The icons, the widgets and the bars are ready in the same way. A bar is a surface of its own, so its picture goes with the very frame
 * in which that surface appears: neither twice on the screen, nor missing in between.
 */
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>
#include <memory>
#include <string>
#include <utility>
#include <vector>
#include <wayfire/core.hpp>
#include <wayfire/opengl.hpp>
#include <wayfire/option-wrapper.hpp>
#include <wayfire/output.hpp>
#include <wayfire/output-layout.hpp>
#include <wayfire/per-output-plugin.hpp>
#include <wayfire/plugin.hpp>
#include <wayfire/plugins/common/shared-core-data.hpp>
#include <wayfire/plugins/ipc/ipc-method-repository.hpp>
#include <wayfire/scene-operations.hpp>
#include <wayfire/scene-render.hpp>
#include <wayfire/scene.hpp>
#include <wayfire/signal-definitions.hpp>
#include <wayfire/util.hpp>
#include <wayfire/view.hpp>
#include <wayfire/nonstd/wlroots-full.hpp>

namespace
{
constexpr int MOST = 8192;                     /* dots on a side */

struct picture_t
{
    GLuint tex = 0;
    int width = 0, height = 0;

    ~picture_t()
    {
        if (tex)
        {
            OpenGL::render_begin();
            GL_CALL(glDeleteTextures(1, &tex));
            OpenGL::render_end();
        }
    }
};

using file_t = std::unique_ptr<FILE, int (*)(FILE*)>;
file_t open_file(const std::string& path)
{
    return file_t{path.empty() ? nullptr : fopen(path.c_str(), "rb"), [] (FILE *f) { return f ? fclose(f) : 0; }};
}

/* "WIDTH HEIGHT", "255", then the bytes of each dot: three, or four with how much is seen through it. */
std::shared_ptr<picture_t> read_dots(FILE *file, int bytes)
{
    int w = 0, h = 0;
    if ((fscanf(file, "%d %d 255", &w, &h) != 2) || (w < 1) || (h < 1) || (w > MOST) || (h > MOST) || (fgetc(file) != '\n'))
    {
        return nullptr;
    }

    std::vector<unsigned char> dots((size_t)w * h * bytes);
    if (fread(dots.data(), 1, dots.size(), file) != dots.size())
    {
        return nullptr;
    }

    const GLenum kind = (bytes == 4) ? GL_RGBA : GL_RGB;
    auto picture = std::make_shared<picture_t>();
    picture->width  = w;
    picture->height = h;
    OpenGL::render_begin();
    GL_CALL(glGenTextures(1, &picture->tex));
    GL_CALL(glBindTexture(GL_TEXTURE_2D, picture->tex));
    GL_CALL(glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR));
    GL_CALL(glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR));
    GL_CALL(glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE));
    GL_CALL(glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE));
    GL_CALL(glPixelStorei(GL_UNPACK_ALIGNMENT, 1));
    GL_CALL(glTexImage2D(GL_TEXTURE_2D, 0, kind, w, h, 0, kind, GL_UNSIGNED_BYTE, dots.data()));
    GL_CALL(glPixelStorei(GL_UNPACK_ALIGNMENT, 4));
    GL_CALL(glBindTexture(GL_TEXTURE_2D, 0));
    OpenGL::render_end();
    return picture;
}

/* "P6", a line of comment, then the dots. */
std::shared_ptr<picture_t> read_picture(const std::string& path)
{
    auto file = open_file(path);
    char mark[8] = "";
    if (!file || (fscanf(file.get(), "%7s #%*[^\n] ", mark) != 1) || (std::string(mark) != "P6"))
    {
        return nullptr;
    }

    return read_dots(file.get(), 3);
}

/* A picture that lies on the wallpaper, and the surface it stands for: none for what the desktop itself draws. */
struct piece_t
{
    std::string stands_for;
    std::shared_ptr<picture_t> picture;
    gl_geometry at{};
};

/* Any number of them, one after the other: "ICONS" and the display, or "PIECE", the display and the name of the surface; then the size of the
 * display, the place on it, and the dots. Only for that display, and only in that size. */
std::vector<piece_t> read_pieces(const std::string& path, wf::output_t *output)
{
    std::vector<piece_t> all;
    auto file = open_file(path);
    char mark[8] = "";
    while (file && (all.size() < 16) && (fscanf(file.get(), "%7s", mark) == 1))
    {
        char name[64] = "", surface[64] = "";
        int w = 0, h = 0, x = 0, y = 0, wide = 0, high = 0;             /* thousandths */
        const bool piece = std::string(mark) == "PIECE";
        if ((!piece && (std::string(mark) != "ICONS")) || (fscanf(file.get(), "%63s", name) != 1) || (piece && (fscanf(file.get(), "%63s", surface) != 1)) ||
            (fscanf(file.get(), "%d %d %d %d %d %d ", &w, &h, &x, &y, &wide, &high) != 6))
        {
            break;
        }

        auto screen = output->get_relative_geometry();
        if ((output->to_string() != name) || (screen.width * 1000 != w) || (screen.height * 1000 != h))
        {
            if ((fscanf(file.get(), "%d %d 255", &w, &h) != 2) || (w < 1) || (h < 1) || (w > MOST) || (h > MOST) || (fgetc(file.get()) != '\n') || fseek(file.get(), (long)w * h * 4, SEEK_CUR))
            {
                break;
            }

            continue;
        }

        auto picture = read_dots(file.get(), 4);
        if (!picture)
        {
            break;
        }

        all.push_back({surface, picture, {x / 1000.0f, y / 1000.0f, (x + wide) / 1000.0f, (y + high) / 1000.0f}});
    }

    return all;
}

class dawn_node_t : public wf::scene::node_t
{
  public:
    wf::output_t *output;
    std::shared_ptr<picture_t> picture;
    std::vector<piece_t> pieces;               /* the icons and the widgets, which go together with the wallpaper */

    dawn_node_t(wf::output_t *output, std::shared_ptr<picture_t> picture) : node_t(false), output(output), picture(picture)
    {}

    std::string stringify() const override
    {
        return "ashref-dawn";
    }

    wf::geometry_t get_bounding_box() override
    {
        return output->get_relative_geometry();
    }

    /* It covers the screen as the desktop's own does: the middle of it, nothing stretched. */
    gl_geometry place() const
    {
        auto screen = output->get_relative_geometry();
        double k    = std::max((double)screen.width / picture->width, (double)screen.height / picture->height);
        float w = picture->width * k, h = picture->height * k, x = (screen.width - w) / 2, y = (screen.height - h) / 2;
        return {x, y, x + w, y + h};
    }

    void gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push, wf::output_t *shown_on) override;
};

class dawn_instance_t : public wf::scene::render_instance_t
{
    std::shared_ptr<dawn_node_t> self;
    wf::scene::damage_callback push;
    wf::signal::connection_t<wf::scene::node_damage_signal> on_damage = [=] (wf::scene::node_damage_signal *ev)
    {
        push(ev->region);
    };

  public:
    dawn_instance_t(dawn_node_t *node, wf::scene::damage_callback push) : push(push)
    {
        self = std::dynamic_pointer_cast<dawn_node_t>(node->shared_from_this());
        self->connect(&on_damage);
    }

    void schedule_instructions(std::vector<wf::scene::render_instruction_t>& instructions, const wf::render_target_t& target, wf::region_t& damage) override
    {
        auto box = self->get_bounding_box();
        instructions.push_back({.instance = this, .target = target, .damage = damage & box});
        damage ^= box;                         /* nothing behind it is to be seen */
    }

    void render(const wf::render_target_t& target, const wf::region_t& region) override
    {
        wf::texture_t texture{self->picture->tex};
        OpenGL::render_begin(target);
        for (const auto& part : region)
        {
            target.logic_scissor(wlr_box_from_pixman_box(part));
            OpenGL::render_transformed_texture(texture, self->place(), gl_geometry{}, target.get_orthographic_projection(), glm::vec4(1.0f), OpenGL::TEXTURE_TRANSFORM_INVERT_Y);
            for (const auto& piece : self->pieces)
            {
                OpenGL::render_transformed_texture(wf::texture_t{piece.picture->tex}, piece.at, gl_geometry{}, target.get_orthographic_projection(), glm::vec4(1.0f),
                    OpenGL::TEXTURE_TRANSFORM_INVERT_Y);
            }
        }

        OpenGL::render_end();
    }
};

void dawn_node_t::gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push, wf::output_t *shown_on)
{
    if (!shown_on || (shown_on == output))
    {
        instances.push_back(std::make_unique<dawn_instance_t>(this, push));
    }
}

/* The picture of a bar, over the desktop and under every window. */
class bar_node_t : public wf::scene::node_t
{
  public:
    wf::output_t *output;
    piece_t piece;

    bar_node_t(wf::output_t *output, piece_t piece) : node_t(false), output(output), piece(std::move(piece))
    {}

    std::string stringify() const override
    {
        return "ashref-dawn-bar";
    }

    wf::geometry_t get_bounding_box() override
    {
        const auto& a = piece.at;
        const int x = std::floor(a.x1), y = std::floor(a.y1);
        return {x, y, (int)std::ceil(a.x2) - x, (int)std::ceil(a.y2) - y};
    }

    void gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push, wf::output_t *shown_on) override;
};

class bar_instance_t : public wf::scene::render_instance_t
{
    std::shared_ptr<bar_node_t> self;
    wf::scene::damage_callback push;
    wf::signal::connection_t<wf::scene::node_damage_signal> on_damage = [=] (wf::scene::node_damage_signal *ev)
    {
        push(ev->region);
    };

  public:
    bar_instance_t(bar_node_t *node, wf::scene::damage_callback push) : push(push)
    {
        self = std::dynamic_pointer_cast<bar_node_t>(node->shared_from_this());
        self->connect(&on_damage);
    }

    void schedule_instructions(std::vector<wf::scene::render_instruction_t>& instructions, const wf::render_target_t& target, wf::region_t& damage) override
    {
        instructions.push_back({.instance = this, .target = target, .damage = damage & self->get_bounding_box()});
    }

    void render(const wf::render_target_t& target, const wf::region_t& region) override
    {
        OpenGL::render_begin(target);
        for (const auto& part : region)
        {
            target.logic_scissor(wlr_box_from_pixman_box(part));
            OpenGL::render_transformed_texture(wf::texture_t{self->piece.picture->tex}, self->piece.at, gl_geometry{}, target.get_orthographic_projection(), glm::vec4(1.0f),
                OpenGL::TEXTURE_TRANSFORM_INVERT_Y);
        }

        OpenGL::render_end();
    }
};

void bar_node_t::gen_render_instances(std::vector<wf::scene::render_instance_uptr>& instances, wf::scene::damage_callback push, wf::output_t *shown_on)
{
    if (!shown_on || (shown_on == output))
    {
        instances.push_back(std::make_unique<bar_instance_t>(this, push));
    }
}
}

class ashref_dawn_t : public wf::plugin_interface_t
{
    wf::option_wrapper_t<std::string> path{"ashref-dawn/picture"}, icons{"ashref-dawn/icons"};
    wf::shared_data::ref_ptr_t<wf::ipc::method_repository_t> methods;
    std::map<wf::output_t*, std::shared_ptr<dawn_node_t>> nodes;
    std::vector<std::shared_ptr<bar_node_t>> bars;
    wf::wl_timer<false> last;                  /* a bar that never comes must not leave its picture behind */

    wf::signal::connection_t<wf::output_added_signal> on_added = [=] (wf::output_added_signal *ev)
    {
        add(ev->output, read_picture(path));
    };

    wf::signal::connection_t<wf::output_pre_remove_signal> on_removed = [=] (wf::output_pre_remove_signal *ev)
    {
        over(ev->output);
        drop([=] (const bar_node_t& bar) { return bar.output == ev->output; });
    };

    /* The bar itself is there from this frame on. Two may have the same name: the picture is that of the one whose place it has. */
    wf::signal::connection_t<wf::view_mapped_signal> on_mapped = [=] (wf::view_mapped_signal *ev)
    {
        if (bars.empty() || !ev->view->get_output())
        {
            return;
        }

        const auto name = ev->view->get_app_id();
        const auto box  = ev->view->get_bounding_box();
        drop([&] (const bar_node_t& bar)
        {
            const auto& a = bar.piece.at;
            const wf::point_t middle{(int)((a.x1 + a.x2) / 2), (int)((a.y1 + a.y2) / 2)};
            return (bar.output == ev->view->get_output()) && (bar.piece.stands_for == name) && ((box.width < 1) || (box & middle));
        });
    };

    template<class Which> void drop(Which which)
    {
        for (auto it = bars.begin(); it != bars.end();)
        {
            if (which(**it))
            {
                wf::scene::remove_child(*it);
                it = bars.erase(it);
            } else
            {
                ++it;
            }
        }
    }

    void add(wf::output_t *output, std::shared_ptr<picture_t> picture)
    {
        if (picture && !nodes.count(output))
        {
            auto node = nodes[output] = std::make_shared<dawn_node_t>(output, picture);
            for (auto& piece : read_pieces(icons, output))
            {
                if (piece.stands_for.empty())
                {
                    node->pieces.push_back(std::move(piece));
                } else
                {
                    bars.push_back(std::make_shared<bar_node_t>(output, std::move(piece)));
                    wf::scene::add_front(output->node_for_layer(wf::scene::layer::BOTTOM), bars.back());
                }
            }

            wf::scene::add_back(output->node_for_layer(wf::scene::layer::BACKGROUND), node);
        }
    }

    void over(wf::output_t *output)
    {
        if (auto it = nodes.find(output); it != nodes.end())
        {
            wf::scene::remove_child(it->second);
            nodes.erase(it);
        }
    }

  public:
    void init() override
    {
        /* {"output": "eDP-1"}: the desktop on it shows its own wallpaper now. */
        methods->register_method("ashref-dawn/over", [=] (nlohmann::json data) -> nlohmann::json
        {
            const auto before = nodes.size();
            if (data.contains("output") && data["output"].is_string())
            {
                if (auto output = wf::get_core().output_layout->find_output(data["output"].get<std::string>()))
                {
                    over(output);
                    last.set_timeout(3000, [=] () { drop([] (const bar_node_t&) { return true; }); });
                }
            }

            return {{"result", "ok"}, {"taken", before - nodes.size()}};
        });
        auto& layout = wf::get_core().output_layout;
        layout->connect(&on_added);
        layout->connect(&on_removed);
        wf::get_core().connect(&on_mapped);
        if (!wf::get_core().get_all_views().empty())
        {
            return;                            /* taken up while the desktop is there already */
        }

        std::shared_ptr<picture_t> picture;
        for (auto output : layout->get_outputs())
        {
            picture = picture ? picture : read_picture(path);
            add(output, picture);
        }
    }

    void fini() override
    {
        methods->unregister_method("ashref-dawn/over");
        on_added.disconnect();
        on_removed.disconnect();
        on_mapped.disconnect();
        last.disconnect();
        drop([] (const bar_node_t&) { return true; });
        while (!nodes.empty())
        {
            over(nodes.begin()->first);
        }
    }
};

DECLARE_WAYFIRE_PLUGIN(ashref_dawn_t);
