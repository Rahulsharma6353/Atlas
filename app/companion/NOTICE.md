# Atlas Companion notices

The Atlas sage orb, icon generator, frontend, display policy and application
identity are original Atlas work. The shell uses public Tauri APIs and no
restricted character assets, sounds, hooks, credential storage or vendor artwork.

Window placement (physical size, center at the monitor's top edge, size reassertion
after moving across displays), Win32 nonactivation styles, and Tauri tray setup
are adapted from or inspired by the MIT implementation in Coucou's Windows
`src-tauri/src/island.rs` and `tray.rs`. The retained attribution follows.

MIT License

Copyright (c) 2026 Louis Raillé

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

Tauri, its single-instance plugin and public dependencies retain their respective
MIT, Apache-2.0 and other licenses recorded in their package metadata. Cargo.lock
records only the Atlas package and its public dependency graph; its dependency
resolution was seeded from the existing MIT Windows shell's lock for offline use.
