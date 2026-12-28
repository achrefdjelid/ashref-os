/* Ashref OS: how windows open and close, and the curves of every movement.
 *
 * Windows that open and close: Wayfire lets them grow from a third of their size, which is a long way for something so large. Here they set
 * off at nine tenths. A window that is minimised goes straight into its icon and comes back the same way: that is Wayfire's "animate", with a
 * curve of ours.
 *
 * And curves. Wayfire knows three, and the one that settles gently ("circle") begins with a leap: a fifth of the way in the first picture.
 * The movements named in the options "spring" and "settle" get another one: the first sets off softly and comes to rest like a spring without
 * swinging, the second goes on with the speed of the finger that let go.
 *
 * "animate" has to come before this plugin in the list (ashref.core.wfconfig), because its movement is looked at and replaced before every
 * picture.
 */
#include <algorithm>
#include <cmath>
#include <map>
#include <memory>
#include <sstream>
#include <wayfire/config/config-manager.hpp>
#include <wayfire/core.hpp>
#include <wayfire/opengl.hpp>
#include <wayfire/option-wrapper.hpp>
#include <wayfire/output.hpp>
#include <wayfire/per-output-plugin.hpp>
#include <wayfire/render-manager.hpp>
#include <wayfire/plugin.hpp>
#include <wayfire/scene-operations.hpp>
#include <wayfire/scene-render.hpp>
#include <wayfire/signal-definitions.hpp>
#include <wayfire/toplevel-view.hpp>
#include <wayfire/util.hpp>
#include <wayfire/util/duration.hpp>
#include <wayfire/view-helpers.hpp>
#include <wayfire/view-transform.hpp>

namespace
{
double spring(double t)
{
    constexpr double k = 9;
    static const double whole = 1 - (1 + k) * std::exp(-k);
    return (1 - (1 + k * t) * std::exp(-k * t)) / whole;
}

double settle(double t)
{
    constexpr double k = 6;
    static const double whole = 1 - std::exp(-k);
    return (1 - std::exp(-k * t)) / whole;
}

}

class ashref_flow_t : public wf::per_output_plugin_instance_t
{
    wf::option_wrapper_t<double> begin{"ashref-flow/begin"};

    std::map<wf::view_interface_t*, std::shared_ptr<wf::view_interface_t>> opening;
    bool hooked = false;

    /* From here on the way leads to the icon, and that one is left as it is. */
    wf::signal::connection_t<wf::view_minimize_request_signal> on_minimize = [=] (wf::view_minimize_request_signal *ev)
    {
        opening.erase(ev->view.get());
    };

    /* what "animate" does to the window at the same time */
    template<class act_t>
    static bool theirs(wf::view_interface_t *view, act_t act)
    {
        bool any = false;
        for (int kind = 0; kind < 32; kind++)
        {
            if (auto t = view->get_transformed_node()->get_transformer<wf::scene::view_2d_transformer_t>("animation-zoom-" + std::to_string(kind)))
            {
                act(*t);
                any = true;
            }
        }

        return any;
    }

    wf::signal::connection_t<wf::view_mapped_signal> on_mapped = [=] (wf::view_mapped_signal *ev)
    {
        watch(ev->view);
    };

    wf::signal::connection_t<wf::view_pre_unmap_signal> on_unmap = [=] (wf::view_pre_unmap_signal *ev)
    {
        watch(ev->view);
    };

    void watch(wayfire_view view)
    {
        if (theirs(view.get(), [] (auto&) {}))
        {
            opening[view.get()] = view->shared_from_this();
            hook();
        }
    }

    wf::signal::connection_t<wf::view_set_output_signal> on_left = [=] (wf::view_set_output_signal *ev)
    {
        opening.erase(ev->view.get());
    };

    wf::effect_hook_t on_frame = [=] ()
    {
        for (auto it = opening.begin(); it != opening.end();)
        {
            const double least = begin;
            const bool on = theirs(it->first, [=] (auto& t)
            {
                const float q = std::clamp((t.scale_x - 1.0f / 3) * 1.5f, 0.0f, 1.0f);     /* theirs goes from a third to the whole */
                t.scale_x = t.scale_y = least + (1 - least) * q;
            });
            it = on ? std::next(it) : opening.erase(it);
        }

        if (opening.empty())
        {
            return unhook();
        }

        output->render->schedule_redraw();
    };

    void hook()
    {
        /* Before a picture, as "animate" does, and after it: the last one that was added comes last. */
        if (hooked)
        {
            output->render->rem_effect(&on_frame);
        } else
        {
            hooked = true;
        }

        output->render->add_effect(&on_frame, wf::OUTPUT_EFFECT_PRE);
        output->render->schedule_redraw();
    }

    void unhook()
    {
        if (hooked)
        {
            output->render->rem_effect(&on_frame);
            hooked = false;
        }
    }

  public:
    void init() override
    {
        output->connect(&on_minimize);
        output->connect(&on_mapped);
        output->connect(&on_unmap);
        output->connect(&on_left);
    }

    void fini() override
    {
        on_minimize.disconnect();
        on_mapped.disconnect();
        on_unmap.disconnect();
        on_left.disconnect();
        unhook();
        opening.clear();
    }
};

class ashref_flows_t : public wf::per_output_plugin_t<ashref_flow_t>
{
    wf::option_wrapper_t<std::string> springs{"ashref-flow/spring"}, settling{"ashref-flow/settle"};

    static void give(const std::string& names, const std::string& called, double (*curve)(double))
    {
        std::istringstream list{names};
        for (std::string name; list >> name;)
        {
            auto option = std::dynamic_pointer_cast<wf::config::option_t<wf::animation_description_t>>(wf::get_core().config.get_option(name));
            if (option)
            {
                /* the name is told apart, too: two descriptions with the same length and name count as one */
                option->set_value({option->get_value().length_ms, curve, called});
            }
        }
    }

    void curves()
    {
        give(springs, "ashref-spring", spring);
        give(settling, "ashref-settle", settle);
    }

    /* The file with the settings is read again whenever one changes, and knows Wayfire's own curves only. */
    wf::signal::connection_t<wf::reload_config_signal> on_reload = [=] (auto)
    {
        curves();
    };

  public:
    void init() override
    {
        wf::per_output_plugin_t<ashref_flow_t>::init();
        curves();
        wf::get_core().connect(&on_reload);
    }
};

DECLARE_WAYFIRE_PLUGIN(ashref_flows_t);
