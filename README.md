#### Kur1ous README
Kur1ous is a look development system built around a family of content-addressed binary formats. The family shares one container philosophy, one binary index layout, and one reader code path — so tools, caches, and DCC plugins work uniformly across every .krs* file.

The system exists to solve three problems:

Slow iteration — existing pipelines reload geometry, shaders, and textures on every look change.

Broken hand-offs — looks lose textures, lighting is divorced from the look, DCCs disagree.

Opaque formats — look data is locked inside proprietary scene files.

Kur1ous addresses all three with a diffable, mmap-friendly, content-addressed format family.
