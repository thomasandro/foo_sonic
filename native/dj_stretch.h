#pragma once

#include "search.h"

namespace sonic {

inline constexpr unsigned default_stretch_tracks = 3;

bool dj_stretch_enabled();
void toggle_dj_stretch(const SearchRequest& request, unsigned (*track_count)());

}
