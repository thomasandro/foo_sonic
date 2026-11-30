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
    bool discovery = false;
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

struct JourneyOptions {
    DurationRange durations;
    std::optional<unsigned> auto_max;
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

struct IndexError {
    std::string path;
    std::string reason;
    bool available;
};

struct IndexStatus {
    bool exists = false;
    std::size_t indexed = 0;
    std::size_t failed = 0;
    std::size_t library_indexed = 0;
    std::size_t library_failed = 0;
    std::size_t pending = 0;
    std::size_t unsupported = 0;
    std::vector<IndexError> errors;
};

struct RetrySummary {
    std::size_t total = 0;
    std::size_t recovered = 0;
    std::size_t failed = 0;
    std::size_t deferred = 0;
    std::size_t unchanged = 0;
};

using WriteLibraryPaths = std::function<std::size_t(std::ostream&)>;
using IndexProgress = std::function<void(std::size_t, std::size_t, std::size_t)>;

std::filesystem::path utf8_path(const std::string& path);
std::vector<std::string> find_neighbors(const SearchRequest& request,
                                        const std::function<void()>& guard);
std::vector<std::string> find_journey(const std::filesystem::path& root,
                                    const std::filesystem::path& database,
                                    const std::vector<JourneyStop>& stops,
                                    const JourneyOptions& settings,
                                    const std::function<void(std::ostream&)>& write_durations,
                                    const std::function<void(std::size_t, std::size_t)>& progress,
                                    const std::function<void()>& guard);
IndexSummary index_library(const std::filesystem::path& root, const std::filesystem::path& database,
                           const WriteLibraryPaths& write_paths, const IndexProgress& progress,
                           const std::function<void()>& guard, bool create_index = false);
IndexStatus read_index_status(const std::filesystem::path& root, const std::filesystem::path& database,
                             const WriteLibraryPaths& write_paths, const std::function<void()>& guard);
RetrySummary retry_index_errors(const std::filesystem::path& root, const std::filesystem::path& database,
                                const IndexProgress& progress, const std::function<void()>& guard);

}
