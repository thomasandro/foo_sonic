# Foo Sonic 0.6.0 for Windows x64

Run **Preferences → Components → Install** in foobar2000 and choose the bundled
`.fb2k-component`. In a new profile, add your music to the foobar2000 media library
and choose **Library → Foo Sonic → Index new or changed tracks**. The index is
created in the profile at `foo_sonic/sonic.sqlite3`.

Existing users can keep their SQLite index in place via **Preferences → Advanced
→ Tools → Foo Sonic → SQLite index path**. The package includes an isolated
Python environment and uses its own copy of the audio decoders. Indexing and
playlists work offline.

## Third-party notices and sources

- **foobar2000 SDK and pfc**. The notices are in
  `licenses/foobar2000-SDK.txt` and `licenses/pfc.txt`.
- **CPython 3.13.17**. The Windows embeddable distribution is from
  [Python.org](https://www.python.org/downloads/release/python-31317/).
  Its license is in `engine/python/LICENSE.txt`. The installed `._pth` points
  to the packages and Foo Sonic alongside the runtime.
- **Python packages**. NumPy 2.2.6, ONNX Runtime 1.23.2, and their dependencies are
  the pinned PyPI wheels. Their notices and license files are in their
  respective `.dist-info` directories under `engine/packages/`.
- **MusiCNN**. `engine/data/musicnn_embedding.onnx` is the unchanged embedding
  model from [AudioMuse-AI v5.0.0-model](https://github.com/NeptuneHub/AudioMuse-AI/releases/tag/v5.0.0-model).
  The [AudioMuse-AI notice](https://github.com/NeptuneHub/AudioMuse-AI/blob/main/LICENSE)
  identifies the MusiCNN model as ISC. The original license is included as
  `licenses/MusiCNN-ISC.txt`.
- **FFmpeg and FFprobe**. The executables and shared libraries under
  `engine/ffmpeg/bin/` are the unmodified LGPL shared members of
  `ffmpeg-n8.1.3-41-ga8029b6528-win64-lgpl-shared-8.1.zip` from the
  [FFmpeg-Builds release](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/autobuild-2026-11-26-12-56).
  License texts are in `licenses/`. The companion `foo_sonic-0.6.0-ffmpeg-source.zip`
  provides [the upstream FFmpeg revision](https://github.com/FFmpeg/FFmpeg/tree/a8029b6528fecbcb5d99b331cfc76e6467b9bc77)
  and the [build recipes and patches](https://github.com/FFmpeg-Builds/FFmpeg-Builds/tree/d05871a37b5fc80e00714c708edec35c7b9ebfb0).
  The recipes record the sources and build settings of the additional libraries
  compiled into the shared build.
- **Microsoft Visual C++**. The app-local C++ runtime DLLs come from the
  Visual Studio x64 CRT REDIST directory and are subject to the
  [Microsoft redistribution terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files).
