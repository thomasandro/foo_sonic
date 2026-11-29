#pragma once

#include <cstddef>
#include <filesystem>
#include <functional>
#include <iosfwd>
#include <optional>
#include <string>
#include <vector>

namespace sonic {

struct SearchRequest {
    std::filesystem::path root;
    std::filesystem::path database;
    std::filesystem::path seed;
};

inline constexpr unsigned default_intermediate_tracks = 9;
inline constexpr unsigned max_intermediate_tracks = 20;

struct JourneyStop {
    std::filesystem::path path;
    unsigned tracks_after = default_intermediate_tracks;
};

struct DurationRange {
    std::optional<unsigned> minimum;
    std::optional<unsigned> maximum;

    bool active() const { return minimum.has_value() || maximum.has_value(); }
};

struct IndexSummary {
    std::size_t examined = 0;
    std::size_t indexed = 0;
    std::size_t unchanged = 0;
    std::size_t failed = 0;
    std::size_t known_errors = 0;
    std::size_t deferred = 0;
    std::size_t skipped = 0;
};

std::filesystem::path utf8_path(const std::string& path);
std::vector<std::string> find_neighbors(const SearchRequest& request,
                                        const std::function<void()>& guard);
std::vector<std::string> find_journey(const std::filesystem::path& root,
                                    const std::filesystem::path& database,
                                    const std::vector<JourneyStop>& stops,
                                    const DurationRange& durations,
                                    const std::function<void(std::ostream&)>& write_durations,
                                    const std::function<void(std::size_t, std::size_t)>& progress,
                                    const std::function<void()>& guard);
IndexSummary index_library(const std::filesystem::path& root, const std::filesystem::path& database,
                           const std::function<std::size_t(std::ostream&)>& write_paths,
                           const std::function<void(std::size_t, std::size_t, std::size_t)>& progress,
                           const std::function<void()>& guard, bool create_index = false);

}
