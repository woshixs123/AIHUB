# Changelog

AIHUB follows [Semantic Versioning](https://semver.org/).
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.4beta] - 2026-12-31

- Import model labels individually. Already added labels are disabled. Removed the bulk import button and the centered summary message.
- Adjusted the skeleton toolbar and canvas layout while preserving keypoint order and flip mappings. The Images card now uses a text-only heading like the other dashboard cards.

## [0.1.3beta] - 2026-12-31

- Added image classification and 2D pose import, export and training, skeleton labels, keypoint visibility, a COCO 17-point template and pose auto-annotation.
- Added project previews, Top-1/Top-5 and pose metrics. Training warns once and automatically copies images if linking fails. Read or copy failures stop preparation.
- The dashboard counts active images. Back up PostgreSQL before upgrading. Downgrade is blocked while skeleton records exist.

## [0.1.2beta] - 2026-12-31

- Keep native masks by default and validate label mappings against the selected output. Add regions of interest for frame and task inference and protect existing annotations during regional runs.
- Include masks in segmentation training and dataset exports. Report split contours, lost holes and invalid annotations.
- Adjust 2D context menus and model controls, localize tracking parameters, and document the license and changelog in OpenAPI.
- Separate production dependencies, verified weights and application packaging in Docker builds. Reuse verified wheels across equivalent package indexes.
- Native and Docker deployments now share data directory settings, build proxy options, Python package index settings and application defaults. PyPI is the default index. Legacy native paths remain supported. Self-registration defaults to off.
- Native Windows deployments use one Nginx worker. Training logs now use a fixed dark background without a theme toggle.

## [0.1.1beta] - 2026-12-28

- Only project owners and administrators can change or clear project assignments. Assignees can still edit project names and labels. Bulk assignment is disabled if any selected project is ineligible.
- Removed two historical validation reports and their endpoint. Third-party notices now ship as a plain text file for offline reading.

## [0.1.0beta] - 2026-12-25

- About now includes a paginated changelog with release history available on the local network. The license page covers project licensing, third-party licenses and open source acknowledgements. Both pages open in the interface language. Switch between Chinese and English to the right of the title.
- Import YOLO `.pt` and `.onnx` weights on the Models page. Run inference on the current image and edit the results in the workspace, or annotate all valid frames from the task page. Supported tasks include detection, segmentation, oriented bounding boxes and image classification.
- Batch annotation commits cleanup and new results together after inference finishes. Cancellation, inference errors and annotation version conflicts preserve existing annotations. Cancel from the task page or the request list.
- YOLO loads models on demand and serializes inference. By default, up to two models stay resident and expire after 20 idle minutes. Queuing training blocks new automatic annotation requests. Training starts after in-flight inference and the active batch finish and the models unload.
- Updated SAM2 instructions, the object sidebar and model details. Switching mask output preserves compatible label mappings. Canceling an import clears the file selection.
- Before upgrading, finish or cancel active annotation batches and apply migration `c73100000007`. The backend uses `onnxruntime-gpu` for ONNX inference. Removed `onnxruntime-web` from the frontend.

## [0.0.22beta] - 2026-12-24

- Fixed a redirect loop between the gateway and backend when listing models, including redirects cached by browsers. The gateway retains its 60-second read timeout for single-frame calls.
- If the server does not respond to a model list request, the UI shows the original error and avoids a second error when reading the status code.

## [0.0.21beta] - 2026-12-23

- The built-in SAM2 model warms up in the background at startup. Failures are logged and can be retried. All SAM models share an in-memory feature cache per API process. The default limits are 30 frames and 500 MiB. Entries expire after 20 idle minutes and are released during expired request cleanup.
- Interactive segmentation runs in a dedicated thread pool. Each model accepts up to eight waiting requests. After five seconds in the queue, users see a busy message. Single-frame calls have a 30-second browser timeout and a 60-second gateway read timeout.
- The API process attempts to release unused GPU memory before starting each training subprocess.

## [0.0.20beta] - 2026-12-21

- Training details now use the project page's navigation, editable title and creation information. Run details appear in two columns above tabs for GPU-wide peaks, curves and logs. Logs support light and dark backgrounds and filter terminal control characters. Download, cancel and delete are in the upper-right actions menu.
- Run owners and administrators can rename training runs. Other open training pages update automatically.
- Assign a user from a training card or details page. On success, the assignee receives one notification if outgoing mail and the recipient address are configured. Assignment leaves access permissions unchanged.
- Background jobs show their latest duration, reclaimed space and schedule. Memory, GPU memory and disk peaks show usage and total capacity at the time of the peak.

Apply the database migration when upgrading. Existing runs start unassigned.

## [0.0.19beta] - 2026-12-20

- Each project can have one queued or running training job. Jobs across projects share a FIFO queue. The project picker shows training status and limits search results.
- By default, each project keeps its five most recent ended runs indefinitely. Cleanup removes older database records and their `run_<id>` directories, prioritizing queued runs canceled before startup. `TRAINING_RETENTION_ENABLED` controls this independently of `STORAGE_CLEANUP_APPLY`.
- Imported models live in a separate directory outside training history cleanup. The database migration enables `pg_trgm` for project name searches and limits active runs per project.

Pause new submissions before upgrading. If a project has multiple `queued` or `running` records, migration stops and preserves the queue. Deployment removes ended runs and artifacts beyond the retention limit. To review history first, deploy with `TRAINING_RETENTION_ENABLED=false` and enable cleanup later. Deleted artifacts can only be restored from backups.

## [0.0.18beta] - 2026-12-18

- Multiple administrators can submit training jobs. Jobs run one at a time in submission order and read the latest annotations when preparation begins. Wait for active training to finish before upgrading.
- Fixed incomplete restoration of global settings when starting training from a project. The option to keep unlabeled images now persists.
- Added live training progress and log updates. Improved log rotation, training supervision and storage cleanup. System information now shows resource usage charts and lets administrators switch between two-minute trends and peaks.
- Temporarily hid the model import button.

## [0.0.17beta] - 2026-12-18 (hotfix)

- Fixed YOLO segmentation contours being interpreted as detection boxes when importing project datasets or task and job annotations. Select the matching detection, segmentation or oriented box format. Reimport affected contours from the original archive.
- Validation splits prioritize rare classes while keeping at least one training image per class. New runs keep unlabeled images by default, with an option to exclude them. Saved annotations are ready for training even before a job is marked complete.

## [0.0.16beta] - 2026-12-17

- Load the annotation workspace and canvas when opening a job. Load guides and training curves on demand. Precompute card heights to reduce flicker when switching project, task and job lists.
- Combined type checks for the frontend and three subpackages. Native and Docker builds reuse TypeScript's incremental cache. Migrated to Sass modules and resolved division deprecation warnings.
- Native startup shows step durations and access URLs by default, with detailed logs for failed steps. Use `python run.py --verbose` for full logs.

## [0.0.15beta] - 2026-12-17

- Saving via the button or Ctrl+S shows confirmation for two seconds. The annotation deletion dialog resets each time it opens, limits input to the job's frame range and rejects reversed ranges.
- Admin request counts, the request list and automatic annotation endpoints use the same expiration rules. Canceling queued requests removes them. Canceling running requests records an end time. Cleanup removes expired records every minute while keeping active requests and exported files.

## [0.0.14beta] - 2026-12-17

- Deleting a training run retries temporary export cleanup and preserves data referenced by other runs. The admin overview counts training datasets for existing runs and refreshes when the browser tab regains focus. Disk capacity identifies free space on the data directory's filesystem.
- Use `python run.py` on Windows, Linux and WSL. The launcher syncs dependencies, builds the frontend as needed, applies migrations, starts FastAPI and Nginx, checks the home page and API, then prints the access URL. Press Ctrl+C to stop.
- Python replaces `scripts/deploy.ps1` and `scripts/nginx-windows.ps1`. Nginx serves `ui/dist` directly. Configuration, logs and temporary files live in `.cache/native-nginx`, preserving system configuration.
- Renamed the native and Docker templates to `.env.native.example` and `.env.docker.example`. Existing root `.env` files still work. Leave `NGINX_HOME` empty if Nginx is on PATH.

## [0.0.13beta] - 2026-12-17

- Simplified Docker and Windows configuration templates while retaining commands for secret generation, administrator setup and password changes.
- Native Windows deployments read the Nginx public port and backend address from the root `.env`. The development proxy and console output follow those settings. Failed Nginx configuration generation restores the original file.

## [0.0.12beta] - 2026-12-17

- Updated the magic wand icon and added keyboard access to AI assistance. Interactive segmentation, automatic annotation and tracking tabs reflect available models. Refreshing the list preserves valid selections by ID.
- SAM mask previews have outlines that adapt to zoom. Rectangle drawing uses a segmented control for two-point and four-point modes.
- When sorting by layer, the sidebar shows object counts. Expand or collapse each list and show or hide filtered objects on that layer. Restored the layer 0 heading.

The following fixes follow CVAT v2.86.0 (`ee5330a`).

- List filters validate fields, numeric ranges and dates. Use `in` with `[field, array]` for membership and `[search term, field]` for substring matching. Incorrect argument order returns 422.
- YOLO project imports decode images, skip corrupt files and report the count and first affected path. If all images are corrupt, the import rolls back new tasks and labels.
- Single-frame and batch annotation preserve detector occlusion flags. Missing flags default to visible.
- Failed undo and redo operations preserve the history entry so users can retry.

## [0.0.11beta] - 2026-12-17

- Task creation accepts images and ZIP files. In batch creation, each file becomes a separate task.
- Adopted CVAT's TUS chunked uploads. Fixed uploads larger than 2 MiB and predefined ordering when mixing large and small files. Clients can retry the completion request.
- ZIP imports from local and shared directories scan nested folders, preserve relative paths and support an optional JSONL ordering manifest. Results show image, skipped file, nested archive and job counts.
- Validate archive paths, file counts, extracted size, image readability and available storage. Ambiguous matches between YOLO annotations and images with the same name produce an error.
- No database migration is required.

## [0.0.10beta] - 2026-12-16

- Project and standalone task creation validate and submit pending labels. Users can add labels continuously, go back or import labels in bulk from a model. Unsupported skeleton structures are blocked.
- Upload completion applies ordering, start and stop frames, step, image quality, segmentation, overlap and chunk settings. Added Chinese help text and issue tracker support.
- Original images and compressed chunks support range requests. The cache defaults to 2 GiB and skips writes when free space falls below 10 GiB.
- Deduplicated list requests, parallelized initial detail and annotation loading, and standardized card clicks and bulk selection.
- Apply Alembic migration `ab10d6749001` when upgrading. Existing tasks retain their original job layout and 36-frame chunks.

## [0.0.9beta] - 2026-12-16

### Fixed

- Docker builds separate the project version from third-party dependencies. Version-only changes reuse the training dependency, built-in model and npm layers. Installation and bundling still use the actual version.
- uv and npm use separate BuildKit caches. The uv download cache stays outside the image's virtual environment. Updated disk usage and cache cleanup guidance.

## [0.0.8beta] - 2026-12-16

### Added

- Run natively on Windows with local PostgreSQL, an unpacked Nginx distribution and `uv run aihub run`. Use the `.env.windows.example` template.
- `scripts/nginx-windows.ps1` reads `NGINX_HOME` from the root `.env`. The `-NginxHome` argument takes precedence. The script ignores system environment variables, handles BOMs, CRLF and quotes, and validates replacement markers.
- The README covers both Docker and native Windows deployment. The Windows template explains configuration differences. Updated the architecture documentation.

## [0.0.7beta] - 2026-12-16

### Fixed and changed

- Fixed missing project and task labels after successful saves. Creating or updating a project or standalone task can add, edit and remove `labels` in one transaction following CVAT's `LabelSerializer`. Validation failures roll back the transaction. Update by `id`, remove with `deleted=true`, or delete and recreate a name in one request.
- `PATCH /api/labels/{id}` edits a label's name, color, type and attributes. Add attributes, update them by `id` or remove them with `deleted=true`. Validation follows CVAT for immutable fields, allowed values, defaults and duplicate names. Invalid input returns 400.
- Attribute `values` accept a string or `string[]`. Storage, responses and backup imports use newline separators, correcting the comma splitting in `AttributeOut`. Missing colors are generated from label names.
- Label changes refresh `updated_at` on the parent project or task and its child tasks and jobs, following CVAT's `update_child_objects_on_labels_update`.
- `POST /api/labels` and `DELETE /api/labels/{id}` check project and task visibility. Inaccessible resources return 404, consistent with `get_visible_project` and `get_visible_task`. Providing both `labels` and `project_id` on task creation returns 400. Updates to project tasks ignore `labels` and log a warning.
- Deleting a label also deletes its attributes and existing annotations in `labeled_shapes` and `labeled_tags` through the existing `ON DELETE CASCADE` constraints.

## [0.0.6beta] - 2026-12-16

### Changed

- Each object has its own thumbnail at `previews/project/{id}.jpg`, `previews/task/{id}.jpg` or `previews/job/{id}.jpg`. The first request saves a 256×256 JPEG at quality 82 atomically. Replacing images or changing the first frame leaves that preview intact. Legacy shared thumbnails at `previews/{xx}/{key}_256.jpg` are unused and require manual cleanup.
- Preview responses use `Cache-Control: private, no-cache` with `ETag` and `Last-Modified`. Conditional requests with `If-None-Match` or `If-Modified-Since` support 304 responses. Browsers revalidate fixed preview URLs before reuse.
- Job previews enforce `frame <= stop_frame`. Deleting a project, task or job also attempts to remove its thumbnail in a thread pool. Cleanup failures log a warning without failing deletion. For reused IDs, file modification time and object `created_at` determine whether to regenerate a stale thumbnail.
- Empty projects and tasks without images still return 404 (`preview.empty`) without creating files. Permission checks precede both content and 304 responses.

## [0.0.5beta] - 2026-12-16

### Changed

- Training is limited to one active run across all projects because all subprocesses share GPU 0 on a single-GPU host. `POST /api/trainings` checks all queued and running jobs. Migration `a3d9f1c7e502` adds the partial unique index `uq_training_runs_single_active` for `status IN ('queued','running')`. Concurrent creation conflicts return the same active-run error.
- Added a disk cache for 256×256 JPEG previews following CVAT's `prepare_preview_image` and `MediaCache`. The first frame is resized and saved atomically at `{data_root}/previews/{sha[:2]}/{sha}_256.jpg`. Subsequent requests reuse it with `Cache-Control: private, max-age=86400`. If thumbnail generation fails, the preview uses the original image.
- `GET /api/trainings` follows the shared `list_query` contract. It supports `page`, `page_size` (default 10, maximum 500), `search`, JSONLogic `filter` and `sort` (default `-id`). The server returns the current page and filtered `count`. Search, filtering, sorting and pagination use server-side queries.

## [0.0.4beta] - 2026-12-16

### Fixed

- Set `ipc: host` for the `server` container following Ultralytics' Docker guidance. PyTorch DataLoader workers exchange batches through shared memory. At `workers=4` and `imgsz=1024`, Docker's default 64 MB of `/dev/shm` caused epochs to fail with `RuntimeError: unable to allocate shared memory(shm) ... No space left on device (28)`. The container now uses the host's shared memory. Recreate the server container to apply the change. The existing image works.

## [0.0.3beta] - 2026-12-16

### Changed

- Multi-task exports use `images|labels/{train,val}` with `task{id}_` filename prefixes to distinguish tasks. This replaces the nested `images/task{id}/...` layout that prevented Ultralytics from finding `images/val` through `data.yaml`.
- The site opens at `/projects`. Project card and detail menus now include Train project below Backup project. This opens a new training run with the current project selected.
- Runtime containers set `TORCH_DISABLE_NATIVE_JIT=1` to disable PyTorch 2.14 native Triton JIT operations such as `bmm_outer_product`. Standard ATen/CUDA implementations avoid backward pass failures on slim images without a C compiler.
- Added `PATCH /api/jobs/{id}/data/meta` and `PATCH /api/tasks/{id}/data/meta`. Migration `f7c2b9e4a813` stores deleted frames in `tasks.deleted_frames`. This fixes the 405 Method Not Allowed error when saving deleted frame metadata before annotations. Export and inference skip deleted frames, as in CVAT.
- The README recommends increasing Docker's `builder.gc.defaultKeepStorage` to 100 GB.

## [0.0.2beta] - 2026-12-15

### Changed

- Project, task and job lists implement CVAT's query contract in `server/app/api/list_query.py`. They support `page`, `page_size` (default 10, maximum 500), `search`, JSONLogic `filter` and `sort` (prefix `-` for descending, default `-id`). Fixed slow list navigation, ignored page sizes and the project details page showing 55 pages from the global task count.
- Scheduled cleanup and `aihub prune` share `services/reclaim.py`. Finished runs release export directories and `datasets` rows, keeping `manifest.json` under `runs/run_<id>/` alongside weights, logs and curves. Orphaned exports and run directories expire by TTL. Images in `data/images` without `assets` references expire after a grace period. Cleanup processes exports, orphaned runs and images in that order to remove hard links before reclaiming image space. The command previews changes by default. Use `--apply` to delete.
- `DELETE /trainings/{id}` also removes `runs/run_<id>/`. Running jobs return 409.
- When a hard link falls back to copying across disks, `_link_or_copy` logs the source, destination and error number on the first occurrence. Export completion reports the number and approximate size of copied images. The disk layout section of `aihub doctor` compares `st_dev` for data and exports and warns when storage use will grow with each run.
- `storage.save_image` refreshes the modification time of deduplicated images to prevent cleanup from deleting reused files before the new `assets` row commits.
- The root `.env` groups access, database, authentication, data paths, build sources and proxies, and administrator commands into six sections. Only `JWT_SECRET` requires editing. `AIHUB_PUBLIC_IP` and `AIHUB_PUBLIC_PORT` let startup logs and `aihub doctor` print a usable URL. Set `AIHUB_DATA_DIR` and `AIHUB_SHARE_DIR` separately. `UV_INDEX` selects the build-time PyPI source. The template defaults to official PyPI and includes optional Tsinghua and Alibaba mirrors. Torch stays pinned to the explicit `pytorch-cu130` index in `pyproject.toml`.
- Image builds install the built-in SAM2 `sam2.1_t.pt`, ten YOLO11 weights and default covers in `/app/builtin_models`, separate from user volumes and test models. They survive `docker compose down -v`, data directory changes and removal of host `server/data/`. Runtime checks are read-only. For native use, run `aihub fetch-builtin`. Both environments share the downloader and `server/builtin_models/manifest.txt`.

## [0.0.1] - 2026-12-13

First usable release. AIHUB adapts the annotation workspace, data model and frontend components from [CVAT](https://www.cvat.ai) for YOLO workflows. See `license/LICENSE.en.md` for the MIT License.

### Added

- **Annotation workspace** with rectangles, polygons, polylines, points, ellipses, oriented boxes and masks. Includes keyboard shortcuts, undo and redo, an attributes panel and issue tracking.
- **AI tools** in the magic wand menu. The Prompting tab uses SAM 2.0 for interactive segmentation. Auto-labeling runs a detector on a single frame.
- **Automatic annotation** across an entire task from the task page. Saved shapes depend on the model task.
- **Dataset export** in YOLO 1.0 Detection, Segmentation and Oriented Bounding Boxes formats. Generates `data.yaml`, `classes.txt`, `labels/` and a manifest from labels.
- **Model training** with 98 YOLO11 base options across detect, segment, pose, obb and classify, including ten built-in detection and segmentation weights. Supports iterative multi-label stratification for validation splits, training curves, logs, `.pt` downloads and `.onnx` export.
- **Model management** detects task types and class names from imported `.pt` and `.onnx` weights. Built-in and user models appear separately and support custom covers.
- **Administration** at `/admin` covers the site name, logo, favicon, email, registration, users, roles, audit logs and system overview.
- **Chinese and English interfaces** across the site, including the query builders for resource and annotation filters.

### Changed

- Docker Compose runs three containers (`db`, `server` and `ui`). GPU and training dependencies are part of the main configuration. Removed the separate GPU override and `INSTALL_TRAIN` switch. Training and inference require an NVIDIA GPU.
- Use `aihub createsuperuser` and `aihub changepassword` to manage administrator credentials. Removed administrator passwords from `.env`.
- Completed training runs leave model registration to users so the model list stays manageable.
- The login subtitle and About text follow the interface language. Removed the subtitle and site description fields from administration. The corresponding fields in `/api/server/about` follow `X-Locale`.
- Hid repository and guide icons in the header. The About dialog retained the CVAT website link.

### Fixed

- Fixed a 504 on first opening the training page. The cold `import torch` took 20–90 seconds on the event loop. It now runs in a thread pool with a longer Nginx timeout.
- Single-frame requests dispatch by `kind` to a detector or interactor, fixing the interactive segmentation error when selecting a detector.
- Inference derives shapes from the weight's task. Removed the hardcoded `task="detect"` that treated segmentation models as detectors and forced batch results into rectangles.
- OBB export now fits minimum-area oriented bounding boxes to polygons. The previous rectangle-only logic exported zero boxes for polygon annotations.
- Aligned issue visibility, deletion and assignee read and write permissions with upstream Rego rules.
