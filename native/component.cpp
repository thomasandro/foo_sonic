#include <foobar2000/SDK/foobar2000.h>
#include <foobar2000/SDK/advconfig_impl.h>

#include "journey_dialog.h"
#include "search.h"

#include <algorithm>
#include <cmath>
#include <ostream>
#include <stdexcept>
#include <string_view>
#include <utility>

DECLARE_COMPONENT_VERSION("Foo Sonic", "0.6.0", "Find similar tracks, build sonic journeys, and update a local Foo Sonic index.");
VALIDATE_COMPONENT_FILENAME("foo_sonic.dll");

namespace {

constexpr GUID group_id = {0x956b7842, 0xe18c, 0x4d81, {0x94, 0x36, 0x0c, 0x05, 0xe5, 0xef, 0x1e, 0x8b}};
constexpr GUID action_id = {0xf35507a4, 0x9baf, 0x4157, {0xb8, 0x24, 0x3a, 0xe1, 0xaa, 0xaa, 0xf2, 0xdc}};
constexpr GUID journey_action_id = {0x88f44d1a, 0xbdf8, 0x4d96, {0x86, 0x52, 0xbe, 0xc3, 0xb9, 0x0b, 0x54, 0xd8}};
constexpr GUID library_group_id = {0x8ad4baba, 0xe896, 0x4604, {0x88, 0x82, 0xdd, 0xf2, 0x32, 0x4c, 0x53, 0x07}};
constexpr GUID index_action_id = {0xe891e829, 0x2e9d, 0x4e37, {0xb9, 0x31, 0x89, 0x17, 0xc8, 0xc6, 0xf9, 0xe9}};
constexpr GUID preferences_id = {0xe3bdc3a8, 0xbc79, 0x4a8e, {0xac, 0xda, 0x73, 0xfb, 0x34, 0x58, 0xf3, 0x11}};
constexpr GUID backend_id = {0x12dde044, 0x7da2, 0x4f1b, {0x82, 0x3f, 0xa9, 0x6c, 0xbc, 0x90, 0xb0, 0x24}};
constexpr GUID database_id = {0xfeb91140, 0xe964, 0x4ffa, {0x9f, 0x17, 0x2d, 0x0c, 0x33, 0x82, 0x46, 0x31}};

contextmenu_group_popup_factory group(group_id, contextmenu_groups::root, "Foo Sonic", 0);
mainmenu_group_popup_factory library_group(library_group_id, mainmenu_groups::library,
                                          mainmenu_commands::sort_priority_dontcare, "Foo Sonic");
advconfig_branch_factory settings("Foo Sonic", preferences_id, advconfig_entry::guid_branch_tools, 0);
advconfig_string_factory backend("Folder containing foo_sonic", backend_id, preferences_id, 0, "");
advconfig_string_factory database("SQLite index path", database_id, preferences_id, 1, "");

bool task_active = false; // Accessed on the foobar2000 main thread.

void show_error(const char* message) {
    popup_message::g_show(message, "Foo Sonic", popup_message::icon_error);
}

struct Configuration {
    std::filesystem::path root;
    std::filesystem::path index;
    bool create_index = false;
};

Configuration configuration() {
    const auto legacy = sonic::utf8_path(backend.get().c_str());
    const auto bundled = sonic::utf8_path(core_api::get_my_full_path()).parent_path() / L"engine";
    std::error_code ignored;
    const auto root = std::filesystem::is_regular_file(bundled / L"python" / L"pythonw.exe", ignored)
        ? bundled : legacy;
    auto path = sonic::utf8_path(database.get().c_str());
    if (!path.empty()) return {root, std::move(path), false};
    if (legacy.is_absolute()) {
        auto old_index = legacy / L"data" / L"sonic.sqlite3";
        if (std::filesystem::is_regular_file(old_index, ignored)) return {root, std::move(old_index), false};
    }
    pfc::string8 profile;
    if (!filesystem::g_get_native_path(core_api::get_profile_path(), profile)) {
        throw std::runtime_error("Could not find the local foobar2000 profile for the Foo Sonic index.");
    }
    return {root, sonic::utf8_path(profile.c_str()) / L"foo_sonic" / L"sonic.sqlite3", true};
}

void start_task(const threaded_process_callback::ptr& callback, unsigned flags, const char* title) {
    task_active = true;
    try {
        threaded_process::g_run_modeless(callback,
            flags | threaded_process::flag_show_abort | threaded_process::flag_show_delayed |
                threaded_process::flag_show_item,
            core_api::get_main_window(), title);
    } catch (...) {
        task_active = false;
        throw;
    }
}

class PlaylistSearch : public threaded_process_callback {
public:
    PlaylistSearch(sonic::SearchRequest request, std::string display_name, std::vector<sonic::JourneyStop> stops,
                   sonic::DurationRange durations)
        : request_(std::move(request)), display_name_(std::move(display_name)),
          stops_(std::move(stops)), durations_(durations) {
        if (durations_.active() && std::ranges::any_of(stops_, [](const auto& stop) { return stop.tracks_after > 0; })) {
            library_manager::get()->get_all_items(library_items_);
        }
    }

    void run(threaded_process_status& status, abort_callback& abort) override {
        status.set_item(display_name_.c_str());
        try {
            const auto check_abort = [&] { abort.check(); };
            const auto results = stops_.empty() ? sonic::find_neighbors(request_, check_abort)
                : sonic::find_journey(request_.root, request_.database, stops_, durations_,
                    [&](std::ostream& output) { write_durations(output, status, abort); },
                    [&](size_t completed, size_t total) {
                    status.set_progress(completed, total);
                    if (completed < total) {
                        const auto label = "Connecting pair " + std::to_string(completed + 1) +
                            " of " + std::to_string(total);
                        status.set_item(label.c_str());
                    }
                }, check_abort);
            for (const auto& filename : results) {
                abort.check();
                std::error_code error;
                if (!std::filesystem::is_regular_file(sonic::utf8_path(filename), error)) {
                    if (!stops_.empty()) {
                        throw std::runtime_error("A track became unavailable while creating the journey.");
                    }
                    continue;
                }
                pfc::string8 canonical;
                filesystem::g_get_canonical_path(filename.c_str(), canonical);
                handles_.add_item(metadb::get()->handle_create(canonical.c_str(), 0));
            }
        } catch (const exception_aborted&) {
            throw;
        } catch (const std::exception& error) {
            error_ = error.what();
        }
    }

    void on_done(ctx_t, bool aborted) override {
        task_active = false;
        if (aborted) return;
        if (!error_.empty()) {
            show_error(error_.c_str());
            return;
        }
        if (handles_.get_count() == 0) {
            show_error("No accessible neighbors were found in the index.");
            return;
        }

        try {
            const auto manager = playlist_manager::get();
            const auto name = "Foo Sonic - " + display_name_;
            const auto slot = manager->create_playlist(name.c_str(), name.size(), manager->get_playlist_count());
            if (slot == SIZE_MAX) throw std::runtime_error("Could not create the result playlist.");
            if (!manager->playlist_add_items(slot, handles_, bit_array_false())) {
                manager->remove_playlist(slot);
                throw std::runtime_error("Could not add the results to the playlist.");
            }
            manager->set_active_playlist(slot);
        } catch (const std::exception& error) {
            show_error(error.what());
        }
    }

private:
    void write_durations(std::ostream& output, threaded_process_status& status, abort_callback& abort) {
        status.set_item("Reading track durations from the media library");
        const auto total = library_items_.get_count();
        pfc::string8 native;
        for (t_size index = 0; index < total; ++index) {
            abort.check();
            if (index % 2048 == 0) status.set_progress(index, total);
            const auto& track = library_items_[index];
            if (track->get_subsong_index() != 0) continue;
            metadb_info_container::ptr info;
            if (!track->get_info_ref(info)) continue;
            const double seconds = info->info().get_length();
            if (!(seconds > 0) || !std::isfinite(seconds) ||
                !filesystem::g_get_native_path(track->get_path(), native, abort)) continue;
            const std::string_view path(native.c_str());
            if (path.empty() || path.find_first_of("\t\r\n") != std::string_view::npos) continue;
            output << seconds << '\t' << path << '\n';
        }
        library_items_.remove_all();
    }

    sonic::SearchRequest request_;
    std::string display_name_;
    std::vector<sonic::JourneyStop> stops_;
    sonic::DurationRange durations_;
    metadb_handle_list library_items_;
    metadb_handle_list handles_;
    std::string error_;
};

class SonicCommand : public contextmenu_item_simple {
public:
    GUID get_parent() override { return group_id; }
    unsigned get_num_items() override { return 2; }
    GUID get_item_guid(unsigned index) override { return index == 0 ? action_id : journey_action_id; }
    void get_item_name(unsigned index, pfc::string_base& out) override {
        out = index == 0 ? "Find 20 similar tracks" : "Create sonic journey";
    }
    bool get_item_description(unsigned index, pfc::string_base& out) override {
        out = index == 0 ? "Find similar tracks in the Foo Sonic index and open them in a new playlist."
            : "Arrange the selected tracks and connect them using the Foo Sonic index.";
        return true;
    }
    bool context_get_display(unsigned index, metadb_handle_list_cref tracks, pfc::string_base& out,
                             unsigned& flags, const GUID&) override {
        if (!valid_selection(index, tracks)) return false;
        get_item_name(index, out);
        if (task_active) flags |= FLAG_DISABLED_GRAYED;
        return true;
    }

    void context_command(unsigned index, metadb_handle_list_cref tracks, const GUID&) override {
        if (task_active || !valid_selection(index, tracks)) return;
        try {
            titleformat_object::ptr title;
            titleformat_compiler::get()->compile_safe(title, "[%artist% - ]%title%");
            const bool journey = index == 1;
            sonic::SearchRequest request;
            std::string name;
            std::vector<sonic::JourneyStop> stops;
            sonic::DurationRange durations;
            if (journey) {
                std::vector<sonic::JourneyEntry> entries;
                entries.reserve(tracks.get_count());
                for (t_size i = 0; i < tracks.get_count(); ++i) {
                    auto [path, display] = selected_track(tracks[i], title);
                    entries.push_back({{std::move(path)}, std::move(display)});
                }
                entries.back().stop.tracks_after = 0;
                if (!sonic::edit_journey(entries, durations) || task_active) return;
                name = entries.front().title + " → " + entries.back().title;
                stops.reserve(entries.size());
                for (auto& entry : entries) stops.push_back(std::move(entry.stop));
            } else {
                auto [source, display] = selected_track(tracks[0], title);
                request.seed = std::move(source);
                name = std::move(display);
            }
            auto config = configuration();
            request.root = std::move(config.root);
            request.database = std::move(config.index);
            auto callback = fb2k::service_new<PlaylistSearch>(
                std::move(request), std::move(name), std::move(stops), durations);
            start_task(callback, journey ? threaded_process::flag_show_progress : 0,
                journey ? "Foo Sonic - Creating a sonic journey" : "Foo Sonic - Finding similar tracks");
        } catch (const std::exception& error) {
            show_error(error.what());
        }
    }

private:
    static bool valid_selection(unsigned index, metadb_handle_list_cref tracks) {
        if (index == 0 ? tracks.get_count() != 1 : tracks.get_count() < 2) return false;
        for (t_size i = 0; i < tracks.get_count(); ++i) {
            if (tracks[i]->get_subsong_index() != 0) return false;
        }
        return true;
    }

    static std::pair<std::filesystem::path, std::string> selected_track(
        const metadb_handle_ptr& item, const titleformat_object::ptr& title) {
        pfc::string8 native_path, display;
        if (!filesystem::g_get_native_path(item->get_path(), native_path)) {
            throw std::runtime_error("Select tracks stored in local audio files.");
        }
        item->format_title(nullptr, display, title, nullptr);
        return {sonic::utf8_path(native_path.c_str()), std::string(display.c_str())};
    }
};

contextmenu_item_factory_t<SonicCommand> command;

class LibraryIndex : public threaded_process_callback {
public:
    explicit LibraryIndex(Configuration config) : config_(std::move(config)) {
        library_manager::get()->get_all_items(items_);
    }

    bool empty() const { return items_.get_count() == 0; }

    void run(threaded_process_status& status, abort_callback& abort) override {
        try {
            result_ = sonic::index_library(config_.root, config_.index, [&](std::ostream& manifest) {
                status.set_item("Collecting files from the media library");
                const auto total = items_.get_count();
                std::size_t submitted = 0;
                pfc::string8 native;
                for (std::size_t index = 0; index < total; ++index) {
                    abort.check();
                    if (index % 1024 == 0) status.set_progress(index, total);
                    const auto& item = items_[index];
                    if (item->get_subsong_index() != 0 ||
                        !filesystem::g_get_native_path(item->get_path(), native, abort)) continue;
                    const std::string_view filename(native.c_str());
                    if (filename.empty() || filename.find_first_of("\r\n") != std::string_view::npos) continue;
                    manifest << filename << '\n';
                    ++submitted;
                }
                skipped_ = total - submitted;
                return submitted;
            }, [&](std::size_t examined, std::size_t total, std::size_t indexed) {
                status.set_progress(examined, total);
                const auto message = "Checked " + std::to_string(examined) + " of " +
                    std::to_string(total) + " files. Indexed " + std::to_string(indexed) + ".";
                status.set_item(message.c_str());
            }, [&] { abort.check(); }, config_.create_index);
        } catch (const exception_aborted&) {
            throw;
        } catch (const std::exception& error) {
            error_ = error.what();
        }
    }

    void on_done(ctx_t, bool aborted) override {
        task_active = false;
        if (aborted) return;
        if (!error_.empty()) {
            show_error(error_.c_str());
            return;
        }
        const auto message = "Indexed " + std::to_string(result_.indexed) +
            " new or changed files. Reused " + std::to_string(result_.unchanged) + " entries.\n" +
            std::to_string(result_.failed) + " errors during this update, " +
            std::to_string(result_.known_errors) + " existing errors, " +
            std::to_string(result_.deferred) + " unavailable or changed during indexing, " +
            std::to_string(result_.skipped + skipped_) + " unsupported library items.";
        popup_message::g_show(message.c_str(), "Foo Sonic");
    }

private:
    Configuration config_;
    metadb_handle_list items_;
    sonic::IndexSummary result_;
    std::size_t skipped_ = 0;
    std::string error_;
};

class IndexCommand : public mainmenu_commands {
public:
    GUID get_parent() override { return library_group_id; }
    t_uint32 get_command_count() override { return 1; }
    GUID get_command(t_uint32) override { return index_action_id; }
    void get_name(t_uint32, pfc::string_base& out) override { out = "Index new or changed tracks"; }
    bool get_description(t_uint32, pfc::string_base& out) override {
        out = "Update the existing Foo Sonic index using the foobar2000 media library.";
        return true;
    }
    bool get_display(t_uint32 index, pfc::string_base& out, t_uint32& flags) override {
        get_name(index, out);
        flags = task_active ? flag_disabled : 0;
        return true;
    }
    void execute(t_uint32, ctx_t) override {
        if (task_active) return;
        try {
            auto callback = fb2k::service_new<LibraryIndex>(configuration());
            if (callback->empty()) {
                show_error("The foobar2000 media library is empty.");
                return;
            }
            start_task(callback, threaded_process::flag_show_progress, "Foo Sonic - Updating the index");
        } catch (const std::exception& error) {
            show_error(error.what());
        }
    }
};

mainmenu_commands_factory_t<IndexCommand> index_command;

}
