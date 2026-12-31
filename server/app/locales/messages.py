"""后端消息字典（对应 docs/i18n-plan.md §4.8）。

为什么不用 gettext/Babel：本项目只有 617 条文案、两种语言、也没有 .po 工作流，
一个 dict + `i18n.translate()` 足够；CVAT 上游 `USE_I18N=True` 实际也只用了 4 处 gettext、
没有 locale/ 目录，照搬它反而会造出「看起来一样其实不通用」的假象。

key 规范：`<域>.<语义>`，全小写 + 下划线，参数用 `{name}` 占位。
中文译文**逐字沿用**改造前的硬编码文案（用户会对照旧版检查）；
英文优先照 `cvat-src` 同路径源码取，上游没有对应的写自然英文并在条目上标注。
"""

from __future__ import annotations

DEFAULT_LOCALE = "zh"
LOCALES = ("zh", "en")

MESSAGES: dict[str, dict[str, str]] = {
    # ---------------------------------------------------------------- 认证 / 用户
    # DRF 默认文案，上游同款
    "auth.credentials_missing": {
        "zh": "未提供认证令牌",
        "en": "Authentication credentials were not provided.",
    },
    # dj-rest-auth / DRF 的 Invalid token.（前端 server-proxy 也认这句，见 generalFieldsHelpers）
    "auth.token_invalid": {
        "zh": "无效或过期的令牌",
        "en": "Invalid token.",
    },
    "auth.user_not_found_or_inactive": {
        "zh": "用户不存在或已禁用",
        "en": "User not found or inactive.",
    },
    # DRF PermissionDenied 的自定义说法，比默认 "You do not have permission to perform this action." 更明确
    "auth.admin_required": {
        "zh": "需要管理员权限",
        "en": "Administrator permission is required.",
    },
    "auth.registration_disabled": {
        "zh": "管理员已关闭自助注册，请联系管理员开通账号",
        "en": "Self-registration is disabled, please contact an administrator.",
    },
    # 免登录接口（重发验证邮件）限流；文案与 DRF 的 Throttled 默认语义一致
    "auth.rate_limited": {
        "zh": "请求过于频繁，请稍后再试",
        "en": "Too many requests, please try again later.",
    },
    # djoser: "A user with that username already exists."
    "auth.username_taken": {
        "zh": "用户名已存在",
        "en": "A user with that username already exists.",
    },
    # djoser: "Unable to log in with provided credentials."
    "auth.bad_credentials": {
        "zh": "用户名或密码错误",
        "en": "Unable to log in with provided credentials.",
    },
    # djoser: "User account is disabled."
    "auth.account_disabled": {
        "zh": "账号已禁用",
        "en": "User account is disabled.",
    },
    # 前端 actions/auth-actions.ts 用 message.includes('Unverified email') 判断「是否重发了验证邮件」，
    # 因此英文档必须保留这个前缀；中文档沿用原文（改造前就是中英混排）。
    "auth.email_unverified": {
        "zh": "Unverified email（邮箱尚未验证，已重新发送验证邮件，请查收）",
        "en": "Unverified email. A new verification email has been sent, please check your inbox.",
    },
    "auth.current_password_incorrect": {
        "zh": "当前密码不正确，请重新输入",
        "en": "The current password is incorrect.",
    },
    # Django 表单原文: "The two password fields didn't match."
    "auth.password_mismatch": {
        "zh": "两次输入的新密码不一致",
        "en": "The two password fields didn't match.",
    },
    "auth.email_already_verified": {
        "zh": "邮箱已经验证过了",
        "en": "The email address is already verified.",
    },
    "auth.email_missing": {
        "zh": "该账号没有填写邮箱，请联系管理员",
        "en": "This account has no email address, please contact an administrator.",
    },
    "auth.mail_failed": {
        "zh": "发信失败：{error}",
        "en": "Failed to send the email: {error}",
    },
    "user.not_found": {
        "zh": "用户不存在",
        "en": "User not found",
    },
    "user.self_only": {
        "zh": "只能修改自己的资料",
        "en": "You can only modify your own profile",
    },
    # 对齐 cvat/apps/engine/rules/users.rego 的「角色只由管理员改」：本人越权时给出可执行建议
    "user.role_admin_only": {
        "zh": "不能修改自己的角色或启用状态，请让另一位管理员操作",
        "en": "You cannot change your own role or active state, please ask another administrator to do it",
    },
    "user.email_admin_only": {
        "zh": "邮箱只能由管理员修改",
        "en": "Only an administrator can change the email address",
    },
    "user.role_active_admin_only": {
        "zh": "角色与启用状态只能由管理员修改",
        "en": "Only an administrator can change the role or active state",
    },
    "user.password_via_endpoint": {
        "zh": "请通过修改密码接口（/api/auth/password/change）操作",
        "en": "Use the password change endpoint (/api/auth/password/change) instead",
    },
    "user.email_taken": {
        "zh": "邮箱已被其他账号使用",
        "en": "This email address is already used by another account",
    },
    # ---------------------------------------------------------------- 管理后台
    "admin.mail_verification_precondition": {
        "zh": "开启「强制邮箱验证」前，请先填好系统邮箱地址与授权码，并发送一封测试邮件确认可用",
        "en": (
            "Before enabling mandatory email verification, configure the system email address "
            "and auth code, then send a test email to confirm it works"
        ),
    },
    "admin.cannot_delete_self": {
        "zh": "不能删除自己的账号",
        "en": "You cannot delete your own account",
    },
    "admin.cannot_change_own_role": {
        "zh": "不能修改自己的角色，请让另一位管理员操作",
        "en": "You cannot change your own role, please ask another administrator to do it",
    },
    "admin.cannot_disable_self": {
        "zh": "不能停用自己的账号",
        "en": "You cannot disable your own account",
    },
    # 同时用于 admin 与 users 接口的「最后一个管理员」保护
    "admin.last_admin": {
        "zh": "至少要保留一个启用中的管理员",
        "en": "At least one active administrator must remain",
    },
    "mail.template_unknown": {
        "zh": "未知邮件模板：{name}",
        "en": "Unknown mail template: {name}",
    },
    # ---------------------------------------------------------------- 资源域
    "task.not_found": {
        "zh": "任务不存在",
        "en": "Task not found",
    },
    "project.assign_owner_only": {
        "zh": "只有项目所有者或管理员可以更改项目指派人",
        "en": "Only the project owner or an administrator can change the project assignee.",
    },
    "project.not_found": {
        "zh": "项目不存在",
        "en": "Project not found",
    },
    # 删项目时还有排队中/训练中的训练：训练子进程会继续写 run_<id>/，
    # 先让用户去训练页停掉，再删（见 api/v1/projects.py::delete_project）
    "project.has_active_training": {
        "zh": "项目下还有未结束的训练（#{id} {name}），请先到训练页停止后再删除项目",
        "en": (
            "The project still has a queued or running training (#{id} {name}); "
            "stop it on the trainings page before deleting the project"
        ),
    },
    "job.not_found": {
        "zh": "作业不存在",
        "en": "Job not found",
    },
    # 指派 / 审核对象必须是已存在的用户（上游先取 user 再写，不存在的 id 是 400；
    # 本项目直接写外键会撞 *_assignee_id_fkey 变成 500）
    "engine.assignee_not_found": {
        "zh": "指派的用户不存在",
        "en": "The assigned user does not exist",
    },
    # CVAT 删除权限由 rules/*.rego 判定，越权时是 DRF 的 "You do not have permission to perform this action."；
    # 本项目把「仅创建人或管理员」这一条规则的具体说法直接告诉用户
    "common.delete_owner_only": {
        "zh": "仅创建人或管理员可删除",
        "en": "Only the owner or an administrator can delete it",
    },
    "issue.not_found": {
        "zh": "问题单不存在",
        "en": "Issue not found",
    },
    "issue.target_required": {
        "zh": "缺少 job 或 frame",
        "en": "A job or a frame is required",
    },
    "issue.position_even": {
        "zh": "position 必须是偶数个坐标",
        "en": "Position must contain an even number of coordinates",
    },
    "issue.required": {
        "zh": "缺少 issue",
        "en": "An issue is required",
    },
    "issue.message_empty": {
        "zh": "内容不能为空，且不能只有空白字符",
        "en": "Message must contain at least one non-whitespace character",
    },
    "issue.delete_forbidden": {
        "zh": "只有问题提出者或任务负责人可以删除该问题",
        "en": "Only the issue author or the task owners can delete this issue",
    },
    # ---------------------------------------------------------------- 标注指南
    # 上游 cvat/apps/engine/serializers.py::AnnotationGuideWriteSerializer 的校验文案
    "guide.not_found": {
        "zh": "标注指南不存在",
        "en": "Annotation guide not found",
    },
    "guide.target_required": {
        "zh": "project_id 与 task_id 必须且只能提供一个",
        "en": "Exactly one of project_id or task_id must be specified",
    },
    "guide.already_exists": {
        "zh": "该对象已有标注指南",
        "en": "An annotation guide already exists for this object",
    },
    "asset.not_found": {
        "zh": "资源不存在",
        "en": "Asset not found",
    },
    "asset.too_large": {
        "zh": "资源超过大小上限（{limit} MB）",
        "en": "Maximum size of an asset is {limit} MB",
    },
    "asset.unsupported_type": {
        "zh": "不支持的资源类型，仅支持 {types}",
        "en": "File is not supported as an asset. Supported are {types}",
    },
    "asset.max_count": {
        "zh": "单个指南的资源数量已达上限",
        "en": "Maximum number of assets per guide reached",
    },
    "label.not_found": {
        "zh": "标签不存在",
        "en": "Label not found",
    },
    "label.scope_required": {
        "zh": "project_id 与 task_id 必须且只能提供一个",
        "en": "Exactly one of project_id or task_id must be provided",
    },
    "label.name_required": {
        "zh": "标签名称不能为空",
        "en": "Label name must not be empty",
    },
    "label.name_too_long": {
        "zh": "名称过长（最多 {max} 个字符）",
        "en": "Name is too long (maximum {max} characters)",
    },
    "label.name_duplicate": {
        "zh": "标签名称已存在：{name}",
        "en": "Duplicate label name: {name}",
    },
    "label.deleted_id_required": {
        "zh": "删除标签必须提供 id",
        "en": "Deleted label must have an ID",
    },
    "label.duplicate_id": {
        "zh": "同一请求里重复出现标签 id #{id}",
        "en": "Duplicate label id #{id} in the same request",
    },
    "label.type_invalid": {
        "zh": "不支持的标签类型：{type}",
        "en": "Unsupported label type: {type}",
    },
    "label.color_invalid": {
        "zh": "颜色格式不合法（需为 #RRGGBB 或空）：{color}",
        "en": "Invalid color format (expected #RRGGBB or empty): {color}",
    },
    "label.attribute_not_found": {
        "zh": "标签属性不存在或不属于该标签",
        "en": "Attribute not found or does not belong to this label",
    },
    "label.attribute_name_required": {
        "zh": "属性名称不能为空",
        "en": "Attribute name must not be empty",
    },
    "label.attribute_name_duplicate": {
        "zh": "同一标签下属性名称不能重复：{name}",
        "en": "Duplicate attribute name in label: {name}",
    },
    "label.attribute_type_invalid": {
        "zh": "不支持的属性输入类型：{type}",
        "en": "Unsupported attribute input type: {type}",
    },
    "label.attribute_mutable_invalid": {
        "zh": "属性可变性必须是布尔值",
        "en": "Attribute mutable field must be a boolean",
    },
    "label.attribute_immutable": {
        "zh": "属性字段「{field}」不可修改",
        "en": "Attribute field \"{field}\" cannot be changed",
    },
    "label.attribute_values_restricted": {
        "zh": "单选/下拉属性只能追加候选值，数字属性不可修改候选值",
        "en": "Values can only be appended for radio/select attributes and cannot be changed for number attributes",
    },
    "label.attribute_default_invalid": {
        "zh": "属性默认值不合法：{default_value}",
        "en": "Invalid attribute default value: {default_value}",
    },
    "label.attribute_deleted_id_required": {
        "zh": "删除属性必须提供 id",
        "en": "Deleted attribute must have an ID",
    },
    "label.attribute_duplicate_id": {
        "zh": "同一请求里重复出现属性 id",
        "en": "Duplicate attribute id in the same request",
    },
    "label.attribute_deleted_on_create": {
        "zh": "新建标签时不能删除属性",
        "en": "Attributes cannot be deleted when creating a label",
    },
    "label.delete_use_delete_endpoint": {
        "zh": "请使用 DELETE /api/labels/{id} 删除标签，不能通过 PATCH 更新删除",
        "en": "Please use DELETE /api/labels/{id} to delete labels; deleted=true is not allowed in this endpoint",
    },
    "label.task_project_conflict": {
        "zh": "属于项目的任务不能在创建时携带自己的标签",
        "en": "Task must have only one of labels or project_id",
    },
    "annotation.version_conflict": {
        "zh": "服务器上的标注已更新，本次保存已停止。请先保留本地修改，再刷新页面核对最新标注。",
        "en": "Annotations changed on the server. Save stopped. Keep a copy of your edits before refreshing.",
    },
    "annotation.shape_not_found": {
        "zh": "要更新的形状不存在",
        "en": "The shape to update does not exist",
    },
    "annotation.label_not_found": {
        "zh": "要更新的标签不存在",
        "en": "The label to update does not exist",
    },
    "annotation.unsupported_action": {
        "zh": "不支持的 action：{action}",
        "en": "Unsupported action: {action}",
    },
    # ---------------------------------------------------------------- 数据 / 数据集
    "data.upload_forbidden": {
        "zh": "仅创建人/分配人可上传",
        "en": "Only the owner or the assignee can upload data",
    },
    "data.ready": {
        "zh": "任务数据已就绪",
        "en": "Task data is ready",
    },
    "data.chunk_only": {
        "zh": "仅支持 type=chunk",
        "en": "Only type=chunk is supported",
    },
    "upload.space": {
        "zh": "磁盘空间不足，可用 {free} MiB，写入并保留安全空间需要 {need} MiB",
        "en": "Insufficient storage. Available {free} MiB, required including reserve {need} MiB",
    },
    "upload.limit": {
        "zh": "文件大小、图片像素或压缩包容量超限，请检查 {name}",
        "en": "Size, pixel or archive limit exceeded for {name}",
    },
    "upload.invalid": {
        "zh": "图片或 ZIP 文件无效，请检查 {name}",
        "en": "Invalid image or ZIP file {name}",
    },
    "upload.encrypted": {
        "zh": "请先解密压缩包，受保护的文件为 {name}",
        "en": "Decrypt the archive before uploading {name}",
    },
    "upload.empty": {
        "zh": "未找到可用图片，请检查图片格式和压缩包内容",
        "en": "No supported images found. Check the formats and archive contents.",
    },
    "upload.duplicate": {
        "zh": "文件路径重复，请检查 {name}",
        "en": "Duplicate path {name}",
    },
    "upload.incomplete": {
        "zh": "上传尚未完成，请继续上传 {name}",
        "en": "Upload incomplete for {name}",
    },
    "upload.order": {
        "zh": "图片清单或上传顺序与实际文件不一致，请检查 {name}",
        "en": "Manifest or upload order mismatch for {name}",
    },
    "upload.summary": {
        "zh": "已导入 {count} 张图片，跳过 {skipped} 个文件（含 {nested} 个内嵌压缩包），创建 {jobs} 个作业",
        "en": "Imported {count} images, skipped {skipped} files including {nested} nested archives, created {jobs} jobs",
    },
    "dataset.invalid_label": {
        "zh": "{name} 第 {line} 行的类别或坐标无效，请检查标注和所选格式 {format}。",
        "en": "Invalid class or coordinates in {name} at line {line}. Check the labels and selected format {format}.",
    },
    "dataset.invalid_names": {
        "zh": "{name} 的类别配置无效，请检查 names 和类别编号。",
        "en": "Invalid class configuration in {name}. Check names and class IDs.",
    },
    "dataset.ambiguous": {
        "zh": "无法唯一匹配标注文件 {name}，请检查目录结构和同名图片",
        "en": "Cannot uniquely match {name}. Check directory structure and duplicate image names.",
    },
    "data.invalid_options": {
        "zh": "请检查任务数据或参数（{field}）",
        "en": "Check task data or option ({field})",
    },
    "data.chunk_not_found": {
        "zh": "chunk 不存在",
        "en": "Chunk not found",
    },
    "data.image_unrecognized": {
        "zh": "无法识别的图片: {name}",
        "en": "Unrecognized image: {name}",
    },
    "data.remote_unsupported": {
        "zh": "暂不支持远程 URL / 云存储导入，请用「共享目录」或本地上传",
        "en": (
            "Remote URL and cloud storage import are not supported yet, "
            "use a shared directory or upload local files"
        ),
    },
    "data.deleted_frames_duplicate": {
        "zh": "删除帧列表中存在重复帧号",
        "en": "Deleted frames cannot repeat",
    },
    "data.deleted_frames_unknown": {
        "zh": "帧 {frames} 超出任务帧范围，无法删除",
        "en": "Unknown frames {frames} requested for removal",
    },
    "data.deleted_frames_not_in_job": {
        "zh": "帧 {frames} 不属于当前作业，无法删除",
        "en": "Frames {frames} do not belong to the job",
    },
    "data.cloud_storage_unsupported": {
        "zh": "暂不支持云存储，cloud_storage_id 必须为空",
        "en": "Cloud storage is not supported; cloud_storage_id must be null",
    },
    "dataset.format_unsupported": {
        "zh": "不支持的导出格式：{format}（可选：{available}）",
        "en": "Unsupported export format: {format} (available: {available})",
    },
    "dataset.format_detection": {
        "zh": "检测框：data.yaml + images/ + labels/，标签为 cls cx cy w h",
        "en": "Bounding boxes: data.yaml + images/ + labels/, labels are cls cx cy w h",
    },
    "dataset.format_segmentation": {
        "zh": "分割多边形：标签为 cls x1 y1 x2 y2 ...（矩形/椭圆用外接框四角）",
        "en": (
            "Segmentation polygons: labels are cls x1 y1 x2 y2 ... "
            "(rectangles and ellipses use their bounding box corners)"
        ),
    },
    "dataset.format_obb": {
        "zh": "旋转框：标签为 cls x1 y1 x2 y2 x3 y3 x4 y4（只导出带旋转角的矩形）",
        "en": (
            "Oriented boxes: labels are cls x1 y1 x2 y2 x3 y3 x4 y4 "
            "(only rotated rectangles are exported)"
        ),
    },
    "dataset.no_file": {
        "zh": "请求里没有文件",
        "en": "No file in the request",
    },
    "dataset.no_annotation_upload": {
        "zh": "没有收到标注文件，请重新上传",
        "en": "No annotation file was received, please upload it again",
    },
    "dataset.preview_frames": {
        "zh": "{frames} 帧 / {shapes} 框",
        "en": "{frames} frames / {shapes} boxes",
    },
    "dataset.exported": {
        "zh": "已导出 {frames} 帧、{shapes} 个框",
        "en": "Exported {frames} frames, {shapes} annotations",
    },
    "dataset.exported_skipped": {
        "zh": "，跳过 {count} 个不支持的对象",
        "en": ", skipped {count} unsupported objects",
    },
    "dataset.imported_annotations": {
        "zh": "已导入 {shapes} 个标注，覆盖 {frames} 帧",
        "en": "Imported {shapes} annotations covering {frames} frames",
    },
    "dataset.imported_unmatched": {
        "zh": "，{count} 个文件未匹配",
        "en": ", {count} files unmatched",
    },
    "dataset.imported_dataset": {
        "zh": "已导入 {frames} 帧、{shapes} 个标注，共 {labels} 个类别",
        "en": "Imported {frames} frames, {shapes} annotations in {labels} classes",
    },
    "dataset.no_file_upload": {
        "zh": "没有收到数据集文件，请重新上传",
        "en": "No dataset file was received, please upload it again",
    },
    "dataset.source_unsupported": {
        "zh": "不支持的数据源类型: {type}",
        "en": "Unsupported data source type: {type}",
    },
    "dataset.image_failed": {"zh": "任务 {task} 帧 {frame} 的图片无法读取或复制，请检查文件、权限及磁盘空间", "en": "Cannot read or copy image in task {task}, frame {frame}. Check permissions and disk space."},
    "dataset.space": {"zh": "剩余空间 {free} 字节，复制当前图片需要 {size} 字节", "en": "Only {free} bytes free, copying this image requires {size} bytes"},
    "dataset.cls_conflict": {"zh": "任务 {task} 帧 {frame} 存在冲突的图级分类标签", "en": "Conflicting image tags in task {task}, frame {frame}"},
    "dataset.cls_samples": {"zh": "分类训练要求类别 {name} 至少有两张内容不同的图片", "en": "Class {name} requires at least two distinct images for training"},
    "dataset.format_classify": {"zh": "按图级标签生成分类目录", "en": "Classification folders from image tags"},
    "dataset.format_pose": {"zh": "骨架及关键点可见性", "en": "Skeletons and keypoint visibility"},
    "dataset.pose": {"zh": "骨架定义或关键点不兼容，请检查 {name}", "en": "Incompatible skeleton definition or keypoints. Check {name}"},
    "label.skeleton": {"zh": "骨架定义无效或已有标注，请检查关键点顺序、类型和连线", "en": "Invalid or in-use skeleton. Check point order, types and edges."},
    "training.copy_notice": {"zh": "训练数据集正在复制图片", "en": "Copying training images"},
    "dataset.invalid_mask": {
        "zh": "任务 {task} 帧 {frame} 实例 {shape} 的掩码数据无效（{reason}）",
        "en": "Invalid mask in task {task}, frame {frame}, shape {shape} ({reason})",
    },
    "dataset.conversion_failed": {
        "zh": "任务 {task} 帧 {frame} 的标注均无法转换为 {scheme}，已停止导出",
        "en": "No annotation in task {task}, frame {frame} can be converted to {scheme}",
    },
    "dataset.mask_holes": {
        "zh": "YOLO 分割仅保留外轮廓，丢失 {count} 个孔洞",
        "en": "YOLO segmentation keeps only external contours, omitting {count} holes",
    },
    "inference.invalid_roi": {
        "zh": "帧 {frame} 的感兴趣区域无效，请输入图像内的整数坐标并确保宽高大于零",
        "en": "Invalid ROI on frame {frame}. Use integer coordinates inside the image with positive width and height",
    },
    "inference.roi_conflict": {
        "zh": "区域推理不支持分类或清理已有标注",
        "en": "ROI cannot be combined with classification or annotation cleanup",
    },
    "sam.roi_prompt": {
        "zh": "提示点和框必须位于感兴趣区域内",
        "en": "Prompts and boxes must be inside the ROI",
    },
    "dataset.no_exportable_frames": {
        "zh": "没有可导出的帧，请先上传图片",
        "en": "No frames to export, upload images first",
    },
    "dataset.exported_nothing": {
        "zh": "没有成功导出任何图片（源文件缺失或无法读取）",
        "en": "No image was exported successfully (source files are missing or unreadable)",
    },
    "dataset.upload_empty": {
        "zh": "上传内容为空",
        "en": "The uploaded content is empty",
    },
    "dataset.no_tasks": {
        "zh": "项目下没有任务，先创建任务并上传图片",
        "en": "The project has no tasks, create one and upload images first",
    },
    "dataset.illegal_path": {
        "zh": "压缩包包含非法路径: {name}",
        "en": "The archive contains an illegal path: {name}",
    },
    "dataset.no_images": {
        "zh": "压缩包里没有图片（支持 jpg/png/bmp/webp/tif）",
        "en": "The archive contains no images (jpg/png/bmp/webp/tif are supported)",
    },
    "dataset.unreadable_images": {
        "zh": "压缩包里的图片都无法解析。{example}",
        "en": "None of the images in the archive can be decoded. {example}",
    },
    "dataset.no_label_files": {
        "zh": "压缩包里没有 YOLO 标签文件（*.txt）",
        "en": "The archive contains no YOLO label files (*.txt)",
    },
    "dataset.no_frame_match": {
        "zh": "没有匹配上任何帧：标签文件名需与图片名一致（不含扩展名）",
        "en": "No frames matched: label files must be named after the images (without extension)",
    },
    "dataset.export_warning_shapes": {
        "zh": "已跳过画面外或无法用所选格式表示的标注。",
        "en": "Skipped annotations outside the frame or unsupported by the selected format.",
    },
    "dataset.skipped_images": {
        "zh": " 已跳过 {count} 张图片。{example}",
        "en": " Skipped {count} image(s). {example}",
    },
    "dataset.image_unreadable": {
        "zh": "{name}: 无法识别的图片",
        "en": "{name}: unrecognized image",
    },
    "dataset.invalid_zip": {
        "zh": "不是有效的 zip 压缩包",
        "en": "Not a valid zip archive",
    },
    # ---------------------------------------------------------------- 请求 / 导出产物
    "request.not_found": {
        "zh": "请求不存在",
        "en": "Request not found",
    },
    "request.expired": {
        "zh": "请求已过期",
        "en": "Request has expired",
    },
    "request.expired_cleaned": {
        "zh": "请求已过期，产物已清理",
        "en": "Request has expired and its artifacts have been cleaned up",
    },
    "request.no_artifact": {
        "zh": "该请求没有可下载的产物",
        "en": "This request has no downloadable artifacts",
    },
    "request.cancelled": {
        "zh": "已取消",
        "en": "Cancelled",
    },
    "request.artifact_missing": {
        "zh": "产物文件已不存在，请重新导出",
        "en": "The artifact file no longer exists, please export it again",
    },
    # ---------------------------------------------------------------- 备份导入
    "backup.exported": {
        "zh": "已备份 {frames} 帧、{shapes} 个对象",
        "en": "Backed up {frames} frames, {shapes} objects",
    },
    "backup.restored": {
        "zh": "已从备份还原 {frames} 帧、{shapes} 个对象",
        "en": "Restored {frames} frames, {shapes} objects from the backup",
    },
    "backup.restored_skipped": {
        "zh": "，跳过 {count} 项",
        "en": ", skipped {count} items",
    },
    "backup.no_file": {
        "zh": "没有收到备份文件，请重新上传",
        "en": "No backup file was received, please upload it again",
    },
    "backup.parse_failed": {
        "zh": "备份解析失败：{error}",
        "en": "Failed to parse the backup: {error}",
    },
    "backup.annotations_unrecognized": {
        "zh": "annotations.json 结构无法识别（既不是数组也不是对象）",
        "en": "Unrecognized annotations.json structure (neither an array nor an object)",
    },
    "backup.jobs_without_annotation_job": {
        "zh": "备份包的 jobs 里没有标注作业，无法推算 segment_size",
        "en": "The backup has no annotation job, cannot derive segment_size",
    },
    "backup.missing_version": {
        "zh": "{filename} 缺少 version 字段，可能不是 CVAT/AIHUB 备份",
        "en": "{filename} has no version field, it may not be a CVAT/AIHUB backup",
    },
    "backup.unsupported_version": {
        "zh": "不支持的备份版本 {version}（本系统仅支持 {supported}）",
        "en": "Unsupported backup version {version} (this system supports only {supported})",
    },
    "backup.custom_segments_without_files": {
        "zh": "备份使用了自定义分段（custom_segments），但作业缺少 files 字段，无法确定帧顺序",
        "en": (
            "The backup uses custom segments, but the job has no files field, "
            "so the frame order cannot be determined"
        ),
    },
    "backup.job_files_mismatch": {
        "zh": "备份里第 {index} 个作业的文件数与帧数不一致",
        "en": "The file count and frame count of job #{index} in the backup do not match",
    },
    "backup.job_frames_out_of_range": {
        "zh": "备份里第 {index} 个作业的 frames 超出 start/stop 区间",
        "en": "The frames of job #{index} in the backup are outside its start/stop range",
    },
    "backup.missing_path": {
        "zh": "备份包里缺少 {path}，可能不是有效的备份文件",
        "en": "The backup is missing {path}, it may not be a valid backup file",
    },
    "backup.invalid_json": {
        "zh": "{path} 不是合法 JSON",
        "en": "{path} is not valid JSON",
    },
    "backup.invalid_jsonl": {
        "zh": "{path} 不是合法的 JSON Lines",
        "en": "{path} is not valid JSON Lines",
    },
    "backup.video_unsupported": {
        "zh": (
            "任务「{name}」是视频任务（chunk_type={chunk_type}），本系统只支持图片任务；"
            "请先在 CVAT 里切成图片帧再备份"
        ),
        "en": (
            "Task \"{name}\" is a video task (chunk_type={chunk_type}), this system only supports "
            "image tasks; split it into image frames in CVAT and back it up again"
        ),
    },
    "backup.pointcloud_unsupported": {
        "zh": "任务「{name}」是三维点云任务，本系统只支持二维图片",
        "en": "Task \"{name}\" is a 3D point cloud task, only 2D images are supported",
    },
    "backup.no_importable_images": {
        "zh": (
            "任务「{name}」的备份里没有可导入的图片"
            "（{count} 项无法识别，可能是压缩包内格式不受支持）"
        ),
        "en": (
            "The backup of task \"{name}\" has no importable images "
            "({count} items were not recognized, the format inside the archive may be unsupported)"
        ),
    },
    # ---------------------------------------------------------------- 训练 / 推理
    "training.base_unknown": {
        "zh": "未知的基座权重：{name}",
        "en": "Unknown base weights: {name}",
    },
    "training.base_missing": {
        "zh": "基座权重 {name} 还没下载，请在下拉框里点下载按钮",
        "en": (
            "The base weights {name} have not been downloaded yet, "
            "click the download button in the model dropdown"
        ),
    },
    "training.task_unsupported": {
        "zh": "暂不支持 {task} 任务的训练（现在支持检测 / 分割 / 旋转框）",
        "en": (
            "{task} training is not supported yet "
            "(detection, segmentation and oriented boxes are)"
        ),
    },
    "training.deps_missing": {
        "zh": "当前镜像没有安装训练依赖（INSTALL_TRAIN=0），无法下载或使用基座权重",
        "en": (
            "This image does not include the training dependencies (INSTALL_TRAIN=0), "
            "so base weights cannot be downloaded or used"
        ),
    },
    "training.export_format": {
        "zh": "只支持导出 onnx 格式",
        "en": "Only the onnx format can be exported",
    },
    "training.no_onnx": {
        "zh": "这个训练还没有导出过 onnx，请先点「导出 onnx」",
        "en": "This training has not been exported to onnx yet, click \"Export onnx\" first",
    },
    "training.onnx_failed": {
        "zh": "导出 onnx 失败：{error}",
        "en": "Failed to export onnx: {error}",
    },
    "training.download_failed": {
        "zh": "下载基座权重 {name} 失败，请检查这台机器能不能访问 GitHub",
        "en": "Failed to download the base weights {name}, check whether GitHub is reachable",
    },
    "training.running": {
        "zh": "训练进行中",
        "en": "Training",
    },
    "training.epoch_of": {
        "zh": "第 {epoch} 轮 / 共 {total} 轮",
        "en": "Epoch {epoch} of {total}",
    },
    "training.epoch_current": {
        "zh": "第 {epoch} 轮训练中 / 共 {total} 轮",
        "en": "Running epoch {epoch} of {total}",
    },
    "training.completed": {
        "zh": "训练完成",
        "en": "Training completed",
    },
    "training.failed": {
        "zh": "训练失败：{error}",
        "en": "Training failed: {error}",
    },
    # 单独的 OOM 文案：原始异常是「CUDA error: out of memory」，用户看不懂该改什么。
    # 由 trainer_worker._is_oom 判定后写入 state.json 的 message。
    "training.oom": {
        "zh": "显存不足（CUDA OOM），请降低 batch 或分辨率（imgsz）后重试",
        "en": "Out of GPU memory (CUDA OOM). Lower the batch size or image size and try again.",
    },
    "training.queued": {
        "zh": "排队中",
        "en": "Queued",
    },
    "training.starting": {
        "zh": "启动训练进程",
        "en": "Starting the training process",
    },
    "training.process_gone": {
        "zh": "训练进程已退出（可能是服务重启或进程被杀），请查看日志",
        "en": (
            "The training process has exited (the service may have restarted "
            "or the process was killed), check the log"
        ),
    },
    "training.not_found": {
        "zh": "训练任务不存在",
        "en": "Training not found",
    },
    # 「能不能看到」之外还有一档「能不能干预」：同项目其他成员可看可下权重，
    # 但不能停 / 删别人的训练（见 trainings.py::_require_run_owner）
    "training.not_owner": {
        "zh": "只有该训练的发起人或管理员可以改名、指派、停止或删除它",
        "en": "Only the user who started this training or an administrator can rename, assign, cancel or delete it",
    },
    # 竞态：建训练时项目刚被删掉（建 run 撞 fk_training_runs_project_id）
    "training.project_gone": {
        "zh": "项目已被删除，无法创建训练",
        "en": "The project has been deleted, the training cannot be created",
    },
    "training.no_log": {
        "zh": "（还没有日志）",
        "en": "(no log yet)",
    },
    "training.no_weights": {
        "zh": "该训练还没有产出权重",
        "en": "This training has not produced any weights yet",
    },
    "training.in_progress": {
        "zh": "训练进行中，请先取消再删除",
        "en": "The training is in progress, cancel it before deleting",
    },
    "training.project_preparing": {"zh": "正在准备数据", "en": "preparing data"},
    "training.project_stopping": {"zh": "正在停止", "en": "stopping"},
    "training.project_finalizing": {"zh": "正在收尾", "en": "finishing"},
    "training.key_conflict": {
        "zh": "该提交标识已用于其他训练参数，请重新提交。",
        "en": "This submission key was used with different parameters.",
    },
    "training.project_busy": {
        "zh": "该项目已有训练 #{id}（{state}），请等待结束或取消后再提交。",
        "en": "Training #{id} for this project is {state}. Wait for it to finish or cancel it first.",
    },
    "training.project_running": {
        "zh": "运行中",
        "en": "running",
    },
    "training.queue_changed": {
        "zh": "训练队列已更新，请刷新后重试。",
        "en": "The training queue changed. Please refresh and retry.",
    },
    "training.epochs_range": {
        "zh": "epochs 需在 1~1000 之间",
        "en": "epochs must be between 1 and 1000",
    },
    "training.imgsz_rule": {
        "zh": "imgsz 需为 32 的倍数且在 64~2048 之间",
        "en": "imgsz must be a multiple of 32 and between 64 and 2048",
    },
    "training.no_frames": {
        "zh": "项目里没有可训练的帧，请先上传图片并标注",
        "en": "The project has no trainable frames, upload and annotate images first",
    },
    "training.no_labels": {
        "zh": "项目没有标签，无法训练",
        "en": "The project has no labels, cannot train",
    },
    "training.no_annotations": {
        "zh": "项目中没有适用于当前模型的有效标注，请检查标注和模型类型。",
        "en": "No usable annotations for this model. Check the annotations and model type.",
    },
    # 英文照 cvat-src 的 SAM2 托管模型描述（services/inference.py 原常量）
    "inference.interactor_description": {
        "zh": "基于 Segment-Anything 2.0 的交互式目标分割",
        "en": "Interactive object segmentation with Segment-Anything 2.0",
    },
    "inference.interactor_help": {
        "zh": "拖动矩形框选目标，或直接点目标内部；绿色是正样本、红色是负样本",
        "en": (
            "Drag a box around the object, or click inside it; "
            "green points are positive samples, red ones are negative"
        ),
    },
    "inference.training": {"zh": "当前存在训练任务，自动标注暂不可用", "en": "Automatic annotation is unavailable during training"},
    "inference.handoff": {"zh": "自动标注显存释放失败，等待重试", "en": "Unable to release GPU memory. Retrying shortly"},
    "inference.waiting": {"zh": "等待当前自动标注任务完成", "en": "Waiting for automatic annotation to finish"},
    "inference.full": {"zh": "自动标注队列已满，请稍后重试", "en": "Automatic annotation queue is full"},
    "inference.timeout": {"zh": "自动标注排队超时，请重试", "en": "Timed out waiting for automatic annotation"},
    "inference.conflict": {"zh": "标注、模型或任务已发生变化，请刷新后重新运行", "en": "Annotations, model or task changed. Refresh and retry"},
    "inference.limit": {"zh": "自动标注结果超过内存上限，请缩小任务规模", "en": "Annotation results exceed the memory limit. Use a smaller task"},
    "inference.canceling": {"zh": "正在取消自动标注", "en": "Canceling automatic annotation"},
    "inference.ended": {"zh": "自动标注已结束，无法取消", "en": "Automatic annotation has already ended"},
    "inference.interrupted": {"zh": "服务重启，自动标注中断", "en": "Automatic annotation interrupted by restart"},
    "inference.threshold": {"zh": "置信度必须在 0 到 1 之间", "en": "Confidence must be between 0 and 1"},
    "inference.unsupported": {"zh": "模型类型或输出格式不支持自动标注", "en": "Unsupported model task or output format"},
    "inference.provider": {"zh": "ONNX CUDA 执行环境不可用，请检查 GPU 依赖", "en": "ONNX CUDA provider unavailable. Check GPU dependencies"},
    "inference.oom": {"zh": "显存不足，请换用较小的模型", "en": "GPU out of memory. Try a smaller model"},
    "inference.queued": {
        "zh": "{name} 排队中",
        "en": "{name} queued",
    },
    "inference.preparing": {
        "zh": "准备模型…",
        "en": "Preparing the model…",
    },
    "inference.frame_failed": {
        "zh": "第 {frame} 帧推理失败：{error}",
        "en": "Inference failed on frame {frame}: {error}",
    },
    "inference.progress_message": {
        "zh": "已处理 {done}/{total} 帧，产生 {made} 个标注",
        "en": "Processed {done}/{total} frames, {made} annotations",
    },
    "inference.finished": {
        "zh": "完成：{frames} 帧，{shapes} 个标注",
        "en": "Done: {frames} frames, {shapes} annotations",
    },
    "inference.failed": {
        "zh": "自动标注失败：{error}",
        "en": "Automatic annotation failed: {error}",
    },
    "inference.unknown_model": {
        "zh": "不认识的模型 id：{model_id}",
        "en": "Unknown model id: {model_id}",
    },
    "inference.model_missing": {
        "zh": "模型不存在或权重文件已丢失",
        "en": "The model does not exist or its weights are missing",
    },
    "inference.busy": {
        "zh": "这个任务已有自动标注在跑，请等它结束",
        "en": "An automatic annotation is already running for this task, wait for it to finish",
    },
    "inference.invalid_flag": {
        "zh": "{field} 只能是布尔值 true 或 false",
        "en": "{field} must be a boolean (true or false)",
    },
    "inference.invalid_mapping": {
        "zh": "请检查模型类别「{label}」的映射，目标标签必须存在且与输出类型兼容",
        "en": "Check the mapping for {label}. The target label must exist and match the output type.",
    },
    "inference.no_label_match": {
        "zh": "模型标签和任务标签一个都对不上，请在映射表里指定",
        "en": "None of the model labels match the task labels, please specify them in the mapping",
    },
    "inference.no_frames": {
        "zh": "任务里没有帧，先上传图片",
        "en": "The task has no frames, upload images first",
    },
    # ---------------------------------------------------------------- 模型
    "model.not_found": {
        "zh": "模型不存在",
        "en": "Model not found",
    },
    "model.cover_suffix": {
        "zh": "封面只支持 {allowed}，收到的是 {suffix}",
        "en": "The cover supports only {allowed}, got: {suffix}",
    },
    "model.cover_empty": {
        "zh": "封面文件是空的",
        "en": "The cover file is empty",
    },
    "model.cover_too_large": {
        "zh": "封面超过 8MB，先压一下",
        "en": "The cover exceeds 8 MB, compress it first",
    },
    "model.weight_suffix": {
        "zh": "只支持 {allowed}，收到的是 {suffix}",
        "en": "Only {allowed} are supported, got: {suffix}",
    },
    "model.file_empty": {
        "zh": "文件是空的",
        "en": "The file is empty",
    },
    "model.file_too_large": {
        "zh": "文件超过 2GB",
        "en": "The file exceeds 2 GB",
    },
    "model.system_undeletable": {
        "zh": "系统自带模型不可删除",
        "en": "Built-in system models cannot be deleted",
    },
    "model.not_owner": {
        "zh": "只有模型的创建者或管理员可以删除它",
        "en": "Only the model owner or an administrator can delete it",
    },
    "model.in_use_training": {
        "zh": "模型「{name}」正被运行中的训练使用，先等训练结束或取消训练",
        "en": "The model \"{name}\" is used by a running training, wait for it to finish or cancel it",
    },
    "model.in_use_inference": {
        "zh": "模型「{name}」正被运行中的自动标注使用，先等它结束",
        "en": "The model \"{name}\" is used by a running auto-annotation, wait for it to finish",
    },
    # 删模型的 409 兜底：任一 training_runs.weights_ref（不限状态）与它指向同一路径
    "model.in_use_weights": {
        "zh": "模型「{name}」的权重仍被训练记录引用，请先删除对应训练记录或执行 aihub models detach-weights",
        "en": (
            "The weights of model \"{name}\" are still referenced by a training record; "
            "delete that training or run aihub models detach-weights first"
        ),
    },
    "model.weight_unreadable": {
        "zh": "读不出这个权重的类别信息：{error}",
        "en": "Cannot read the class information from these weights: {error}",
    },
    # ---------------------------------------------------------------- 预览 / 品牌
    # 站点副标题与描述不再是后台配置项（单值无法随界面语言切换），
    # 但 /api/server/about 的上游契约要求这两个字段，所以按请求语言给一份固定文案。
    # 与前端 locales/zh.json 里的同名 key 保持一致（界面实际渲染的是前端那份）。
    # 前端把这两句按行渲染（signing-layout.tsx 用 <br /> 分隔），
    # 这里用 \n 保持同一份文案：单行太长，两行且第二行略长更好看。
    "site.subtitle": {
        "zh": "标注与训练\n一体化智能平台",
        "en": "Annotate & Train\nOne Smart Platform",
    },
    "site.description": {
        "zh": (
            "AIHUB 是基于 CVAT 深度二次开发的一体化智能标注与训练平台，致力于将数据标注、"
            "模型训练与自动标注整合为统一工作流。系统内置 SAM 2 交互式半自动标注工具，"
            "支持矩形、多边形、折线、点、椭圆、旋转框与掩码等标注类型，并提供数据集导出、"
            "模型训练与批量自动标注能力，帮助团队高效构建高质量训练数据闭环。"
        ),
        "en": (
            "AIHUB is an integrated intelligent annotation and training platform built "
            "through deep secondary development on top of CVAT. It is dedicated to unifying "
            "data annotation, model training and auto-labeling into a single workflow. "
            "The system ships with a built-in SAM 2 interactive semi-automatic annotation "
            "tool, supports rectangles, polygons, polylines, points, ellipses, rotated boxes "
            "and masks, and provides dataset export, model training and batch "
            "auto-labeling capabilities."
        ),
    },
    "changelog.missing": {"zh": "未找到更新日志", "en": "Changelog not found"},
    "license.missing": {
        "zh": "未找到所选语言的许可证文件",
        "en": "License file not found for the selected language",
    },
    "preview.empty": {
        "zh": "暂无预览图",
        "en": "No preview image",
    },
    "branding.suffix": {
        "zh": "{kind} 只支持 {allowed}，收到的是 {suffix}",
        "en": "{kind} supports only {allowed}, got: {suffix}",
    },
    "branding.empty": {
        "zh": "{kind} 文件是空的",
        "en": "The {kind} file is empty",
    },
    "branding.too_large": {
        "zh": "{kind} 超过 2MB，先压一下",
        "en": "The {kind} exceeds 2 MB, compress it first",
    },
    "branding.invalid_svg": {
        "zh": "不是有效的 SVG 文件",
        "en": "Not a valid SVG file",
    },
    "branding.kind.logo": {
        "zh": "导航栏 logo",
        "en": "navbar logo",
    },
    "branding.kind.favicon": {
        "zh": "站点图标",
        "en": "favicon",
    },
    "branding.favicon_not_found": {
        "zh": "站点图标不存在",
        "en": "Favicon not found",
    },
    # CVAT: "{org_slug or org_id} organization does not exist."（cvat/apps/iam/middleware.py:57）
    "organization.not_found": {
        "zh": "组织不存在",
        "en": "Organization does not exist",
    },
    "server.yolo_plugin_description": {
        "zh": "YOLO 检测数据集（labels/*.txt + data.yaml）",
        "en": "YOLO detection dataset (labels/*.txt + data.yaml)",
    },
    "invitation.not_found": {
        "zh": "邀请不存在",
        "en": "Invitation not found",
    },
    # ---------------------------------------------------------------- 交互式分割（SAM）
    "sam.no_prompt": {
        "zh": "没有提示：至少提供一个框或一个点",
        "en": "No prompt: provide at least one box or one point",
    },
    "sam.queue_full": {
        "zh": "当前分割请求较多，请稍后重试。",
        "en": "Too many segmentation requests. Please try again shortly.",
    },
    "sam.queue_timeout": {
        "zh": "分割服务繁忙，等待超时，请稍后重试。",
        "en": "Timed out waiting for segmentation. Please try again shortly.",
    },
    "sam.no_predictor": {
        "zh": "SAM 权重加载后拿不到 predictor，请确认 ultralytics 版本",
        "en": "Cannot get a predictor after loading the SAM weights, check the ultralytics version",
    },
    "sam.frame_unreadable": {
        "zh": "读不到这一帧的图片",
        "en": "Cannot read the image of this frame",
    },
    "sam.encode_failed": {
        "zh": "图像编码失败",
        "en": "Failed to encode the image",
    },
    "lambda.unsupported_type": {
        "zh": "暂不支持的请求类型：{type}（只支持 annotate_task）",
        "en": "Unsupported request type: {type} (only annotate_task is supported)",
    },
    "lambda.task_function_required": {
        "zh": "缺少 task 或 function",
        "en": "A task or a function is required",
    },
    "lambda.task_frame_required": {
        "zh": "缺少 task 或 frame",
        "en": "A task or a frame is required",
    },
    "lambda.frame_not_found": {
        "zh": "这个任务里没有第 {frame} 帧",
        "en": "Frame {frame} does not exist in this task",
    },
    "lambda.image_missing": {
        "zh": "这一帧的图片文件已丢失",
        "en": "The image file for this frame is missing",
    },
    "lambda.segment_failed": {
        "zh": "分割失败：{error}",
        "en": "Segmentation failed: {error}",
    },
    # ---------------------------------------------------------------- GPU（无 CPU 兜底，见 services/gpu.py）
    "gpu.torch_missing": {
        "zh": "没装 torch（{error}）。先执行 uv sync --extra train。",
        "en": "torch is not installed ({error}). Run `uv sync --extra train` first.",
    },
    "gpu.cuda_unavailable": {
        "zh": (
            "本平台只支持 GPU 推理与训练，没有 CPU 兜底。"
            "排查顺序：1) nvidia-smi 能否看到显卡；"
            "2) torch 是否 CUDA 版（uv sync --extra train；PyPI 的 Windows torch 是 +cpu）；"
            "3) 驱动版本是否支持当前 CUDA 轮子。"
        ),
        "en": (
            "This platform only supports GPU inference and training, there is no CPU fallback. "
            "Check in order: 1) can nvidia-smi see the card; "
            "2) is torch a CUDA build (uv sync --extra train; Windows torch from PyPI is +cpu); "
            "3) does the driver support the CUDA wheels in use."
        ),
    },
    # ---------------------------------------------------------------- 共享目录 / 邮件
    "share.path_out_of_range": {
        "zh": "路径超出共享目录范围",
        "en": "The path is outside the shared directory",
    },
    "share.not_found_in_dir": {
        "zh": "共享目录里找不到：{path}",
        "en": "Not found in the shared directory: {path}",
    },
    "share.unsupported_type": {
        "zh": "不支持的文件类型：{name}（只支持图片或 zip）",
        "en": "Unsupported file type: {name} (only images or zip are supported)",
    },
    "mail.plain_text_hint": {
        "zh": "请用支持 HTML 的邮件客户端查看。",
        "en": "Please view this email in a mail client that supports HTML.",
    },
    "mail.not_configured": {
        "zh": "还没有配置系统邮箱（需要邮箱地址 + 授权码）",
        "en": "The system mailbox is not configured yet (an email address and auth code are required)",
    },
    "mail.auth_code_invalid": {
        "zh": (
            "授权码校验失败。请确认填的是邮箱的「授权码」而不是登录密码"
            "（QQ/163 需要在网页版邮箱设置里开启 SMTP 服务并生成授权码）"
        ),
        "en": (
            "Auth code verification failed. Make sure you entered the mail service auth code "
            "instead of the login password (for QQ/163, enable SMTP in the webmail settings "
            "and generate an auth code)"
        ),
    },
    "mail.connect_failed": {
        "zh": "连接 {host}:{port} 失败：{error}",
        "en": "Failed to connect to {host}:{port}: {error}",
    },
    # ---------------------------------------------------------------- 密码策略
    # 对应 CVAT settings/base.py 的 MinimumLengthValidator / MaximumLengthValidator /
    # NumericPasswordValidator（Django 默认文案的中文化）
    "password.too_short": {
        "zh": "密码至少 {min_length} 位",
        "en": "The password must be at least {min_length} characters long",
    },
    "password.too_long": {
        "zh": "密码不能超过 {max_length} 位",
        "en": "The password must be at most {max_length} characters long",
    },
    "password.all_digits": {
        "zh": "密码不能全是数字",
        "en": "The password is entirely numeric",
    },
    # ---------------------------------------------------------------- 配置项校验
    "settings.must_be_bool": {
        "zh": "{label} 必须是布尔值",
        "en": "{label} must be a boolean",
    },
    "settings.must_be_int": {
        "zh": "{label} 必须是整数",
        "en": "{label} must be an integer",
    },
    "settings.out_of_range": {
        "zh": "{label} 需要在 {min}~{max} 之间",
        "en": "{label} must be between {min} and {max}",
    },
    "settings.not_in_choices": {
        "zh": "{label} 只能取 {choices}",
        "en": "{label} must be one of {choices}",
    },
    "settings.too_long": {
        "zh": "{label} 超过 {max} 个字符",
        "en": "{label} must be at most {max} characters",
    },
    "settings.unknown_key": {
        "zh": "未知配置项：{name}",
        "en": "Unknown setting: {name}",
    },
    # json 型配置（目前只有 training.last_params）：给后台 PUT 撞上来时用
    "settings.must_be_object": {
        "zh": "{label} 必须是一个 JSON 对象",
        "en": "{label} must be a JSON object",
    },
    # ---------------------------------------------------------------- 操作回执
    "common.saved": {
        "zh": "已保存",
        "en": "Saved",
    },
    "common.default_restored": {
        "zh": "已恢复默认",
        "en": "Defaults restored",
    },
    "auth.reset_link_invalid": {
        "zh": "链接无效或已过期，请重新申请",
        "en": "The link is invalid or has expired, please request a new one",
    },
    "auth.reset_link_used": {
        "zh": "链接已失效，请重新申请",
        "en": "The link is no longer valid, please request a new one",
    },
    "auth.password_saved": {
        "zh": "新密码已保存",
        "en": "New password has been saved.",
    },
    "auth.verification_resent": {
        "zh": "验证邮件已重新发送到 {email}",
        "en": "A new verification email has been sent to {email}",
    },
    "mail.test_sent": {
        "zh": "已发送到 {to}，请查收（含垃圾箱）",
        "en": "Sent to {to}, please check your inbox (and spam folder)",
    },
    # ---------------------------------------------------------------- 审计摘要
    # 审计摘要按「写入时」的语言落库，历史记录不随界面语言重写（与 Git commit message 同理）
    "audit.user_changes": {
        "zh": "{username}：{changes}",
        "en": "{username}: {changes}",
    },
    "audit.change_email": {
        "zh": "邮箱→{value}",
        "en": "email → {value}",
    },
    "audit.change_role": {
        "zh": "角色→{value}",
        "en": "role → {value}",
    },
    "audit.change_enabled": {
        "zh": "启用",
        "en": "enabled",
    },
    "audit.change_disabled": {
        "zh": "停用",
        "en": "disabled",
    },
    "audit.change_email_verified": {
        "zh": "邮箱已验证",
        "en": "email verified",
    },
    "audit.change_email_unverified": {
        "zh": "邮箱未验证",
        "en": "email not verified",
    },
    "audit.user_deleted": {
        "zh": "删除账号 {username}（遗留无主项目 {projects} 个、任务 {tasks} 个）",
        "en": "Deleted account {username} (leaving {projects} ownerless projects and {tasks} tasks)",
    },
    "audit.settings_updated": {
        "zh": "修改配置：{keys}",
        "en": "Updated settings: {keys}",
    },
    "audit.test_mail": {
        "zh": "测试发信 → {to}",
        "en": "Test email → {to}",
    },
    "audit.mail_template_updated": {
        "zh": "修改邮件模板：{label}（{lang}）",
        "en": "Updated mail template: {label} ({lang})",
    },
    "audit.mail_template_reset": {
        "zh": "恢复默认邮件模板：{label}（{locales}）",
        "en": "Reset mail template: {label} ({locales})",
    },
    "audit.user_created": {
        "zh": "新建账号 {username}（{role}）",
        "en": "Created account {username} ({role})",
    },
    "audit.password_reset": {
        "zh": "重置 {username} 的密码",
        "en": "Reset the password of {username}",
    },
    "audit.users_batch_status": {
        "zh": "{action}：{users}",
        "en": "{action}: {users}",
    },
    "audit.branding_replaced": {
        "zh": "替换{kind}（{filename}）",
        "en": "Replaced the {kind} ({filename})",
    },
    "audit.branding_reset": {
        "zh": "恢复默认 {kind}",
        "en": "Reset the {kind} to default",
    },
    "common.enabled": {
        "zh": "启用",
        "en": "Enabled",
    },
    "common.disabled": {
        "zh": "停用",
        "en": "Disabled",
    },
    # ---------------------------------------------------------------- 通用
    "common.item_separator": {
        "zh": "、",
        "en": ", ",
    },
    "common.unknown": {
        "zh": "未知",
        "en": "Unknown",
    },
    "common.empty": {
        "zh": "空",
        "en": "empty",
    },
    "admin.storage_schedule": {"zh": "每天 02:00", "en": "daily at 02:00"},
    "admin.scan_schedule": {"zh": "每周日 03:00", "en": "Sundays at 03:00"},
    "admin.cache_cleanup_schedule": {
        "zh": "每天 00:00 / 12:00",
        "en": "daily at 00:00 and 12:00",
    },
    "common.no_suffix": {
        "zh": "无后缀",
        "en": "no extension",
    },
    # ------------------------------------------------- 个人访问令牌（PAT）
    "token.not_found": {
        "zh": "访问令牌不存在",
        "en": "Access token not found",
    },
    "token.expired": {
        "zh": "访问令牌已过期",
        "en": "The access token has expired",
    },
    "token.read_only": {
        "zh": "该访问令牌是只读的，不能用于修改数据",
        "en": "This access token is read-only and cannot modify data",
    },
    "token.max_count": {
        "zh": "已达到每人可创建的访问令牌数量上限（{limit} 条）",
        "en": "Maximum number of access tokens per user reached ({limit})",
    },
    "token.cannot_manage": {
        "zh": "使用访问令牌登录的会话不能管理访问令牌",
        "en": "A session authenticated with an access token cannot manage access tokens",
    },
    "token.self_required": {
        "zh": "该接口只能用访问令牌调用",
        "en": "This endpoint can only be used with an access token",
    },
    # ------------------------------------------------- 列表查询契约（分页 / JSONLogic 过滤）
    # 上游 CVAT 用 DRF ValidationError（400）；本项目沿用 FastAPI 422 约定。
    "list.filter_parse_error": {
        "zh": "筛选条件解析失败：{detail}",
        "en": "Invalid filter: {detail}",
    },
    "list.filter_invalid_condition": {
        "zh": "筛选条件格式错误",
        "en": "Invalid filter condition",
    },
    "list.filter_unknown_field": {
        "zh": "不支持按「{field}」字段筛选",
        "en": "Filtering by field '{field}' is not supported",
    },
    "list.filter_unknown_operator": {
        "zh": "不支持筛选操作「{operator}」",
        "en": "Filter operator '{operator}' is not supported",
    },
    "list.filter_invalid_value": {
        "zh": "筛选字段「{field}」的取值无效",
        "en": "Invalid value for filter field '{field}'",
    },
}
