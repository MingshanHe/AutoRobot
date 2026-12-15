Third-party files that ship with the app, so the interface needs neither a network connection nor a build step.

| Folder | Source | Version | License |
| --- | --- | --- | --- |
| three/ | npm `three` | 0.187.0 | MIT |
| mujoco/ | npm `@mujoco/mujoco` (single-threaded) | 3.13.0, must match the Python package | Apache-2.0 |
| fonts/ | npm `@fontsource/pt-sans`, `@fontsource/eb-garamond`, `@fontsource/pt-mono` | 5.3.1 | OFL-1.1 |

One change: `from 'three'` in three/addons is a relative path, so no import map is needed.
