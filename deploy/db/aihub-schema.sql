-- ============================================================================
-- AIHUB 数据库 Schema（参考 CVAT v2.64.0 engine/models.py，图片版 + YOLO 训练扩展）
-- PostgreSQL 16+；开发库：aihub_dev
-- 说明：
--   1) 本文件由 server/app/models 生成（server/scripts/gen_ddl.py），与 ORM 一致
--   2) enum 用 CHECK 约束实现
--   3) 标注属性 jsonb 归一化；图片本地内容寻址去重（assets.sha256）
--   4) 数据集导出仅 txt（datasets 表）；训练闭环 training_runs -> models
-- 执行：psql -U postgres -d aihub_dev -f aihub-schema.sql
-- ============================================================================

CREATE TABLE users (
	id BIGSERIAL NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	email VARCHAR(255), 
	password_hash VARCHAR(255) NOT NULL, 
	role VARCHAR(16) DEFAULT 'user' NOT NULL, 
	is_active BOOLEAN DEFAULT 'true' NOT NULL, 
	is_email_verified BOOLEAN DEFAULT 'true' NOT NULL, 
	last_name VARCHAR(64) DEFAULT '' NOT NULL, 
	first_name VARCHAR(64) DEFAULT '' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_users_role CHECK (role IN ('superuser', 'user')), 
	UNIQUE (username), 
	UNIQUE (email)
);

CREATE TABLE projects (
	id BIGSERIAL NOT NULL, 
	name VARCHAR(256) NOT NULL, 
	owner_id BIGINT, 
	assignee_id BIGINT, 
	assignee_updated_date TIMESTAMP WITH TIME ZONE, 
	bug_tracker VARCHAR(2000) DEFAULT '' NOT NULL, 
	status VARCHAR(16) DEFAULT 'annotation' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_projects_status CHECK (status IN ('annotation', 'validation', 'completed')), 
	FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(assignee_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX idx_projects_assignee ON projects (assignee_id);
CREATE INDEX idx_projects_owner ON projects (owner_id);

CREATE TABLE tasks (
	id BIGSERIAL NOT NULL, 
	project_id BIGINT, 
	name VARCHAR(256) NOT NULL, 
	owner_id BIGINT, 
	assignee_id BIGINT, 
	status VARCHAR(16) DEFAULT 'annotation' NOT NULL, 
	subset VARCHAR(64) DEFAULT '' NOT NULL, 
	segment_size INTEGER DEFAULT '0' NOT NULL, 
	overlap INTEGER, 
	image_quality SMALLINT DEFAULT '50' NOT NULL, 
	size INTEGER DEFAULT '0' NOT NULL, 
	start_frame INTEGER DEFAULT '0' NOT NULL, 
	stop_frame INTEGER DEFAULT '0' NOT NULL, 
	sorting_method VARCHAR(16) DEFAULT 'lexicographical' NOT NULL, 
	bug_tracker VARCHAR(2000) DEFAULT '' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_tasks_status CHECK (status IN ('annotation', 'validation', 'completed')), 
	CONSTRAINT ck_tasks_sorting_method CHECK (sorting_method IN ('lexicographical', 'natural', 'predefined', 'random')), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE, 
	FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(assignee_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX idx_tasks_assignee ON tasks (assignee_id);
CREATE INDEX idx_tasks_project ON tasks (project_id);

CREATE TABLE jobs (
	id BIGSERIAL NOT NULL, 
	task_id BIGINT NOT NULL, 
	assignee_id BIGINT, 
	reviewer_id BIGINT, 
	stage VARCHAR(16) DEFAULT 'annotation' NOT NULL, 
	state VARCHAR(16) DEFAULT 'new' NOT NULL, 
	type VARCHAR(16) DEFAULT 'annotation' NOT NULL, 
	start_frame INTEGER NOT NULL, 
	stop_frame INTEGER NOT NULL, 
	parent_job_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_jobs_stage CHECK (stage IN ('annotation', 'validation', 'acceptance')), 
	CONSTRAINT ck_jobs_state CHECK (state IN ('new', 'in progress', 'completed', 'rejected')), 
	CONSTRAINT ck_jobs_type CHECK (type IN ('annotation', 'ground_truth')), 
	CONSTRAINT ck_jobs_frame_range CHECK (stop_frame >= start_frame), 
	FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE, 
	FOREIGN KEY(assignee_id) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(reviewer_id) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(parent_job_id) REFERENCES jobs (id) ON DELETE SET NULL
);
CREATE INDEX idx_jobs_task ON jobs (task_id);
CREATE INDEX idx_jobs_assignee ON jobs (assignee_id);

CREATE TABLE labels (
	id BIGSERIAL NOT NULL, 
	project_id BIGINT, 
	task_id BIGINT, 
	name VARCHAR(64) NOT NULL, 
	color VARCHAR(8) DEFAULT '' NOT NULL, 
	type VARCHAR(16) DEFAULT 'any' NOT NULL, 
	parent_id BIGINT, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_labels_type CHECK (type IN ('any', 'rectangle', 'polygon', 'polyline', 'points', 'ellipse', 'mask', 'tag')), 
	CONSTRAINT ck_labels_target CHECK (project_id IS NOT NULL OR task_id IS NOT NULL), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE, 
	FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE, 
	FOREIGN KEY(parent_id) REFERENCES labels (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX uq_labels_project_name ON labels (project_id, name) WHERE task_id IS NULL AND parent_id IS NULL AND project_id IS NOT NULL;
CREATE UNIQUE INDEX uq_labels_project_name_parent ON labels (project_id, name, parent_id) WHERE task_id IS NULL AND project_id IS NOT NULL;
CREATE UNIQUE INDEX uq_labels_task_name_parent ON labels (task_id, name, parent_id) WHERE project_id IS NULL AND task_id IS NOT NULL;
CREATE UNIQUE INDEX uq_labels_task_name ON labels (task_id, name) WHERE project_id IS NULL AND parent_id IS NULL AND task_id IS NOT NULL;

CREATE TABLE attribute_specs (
	id BIGSERIAL NOT NULL, 
	label_id BIGINT NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	mutable BOOLEAN DEFAULT 'true' NOT NULL, 
	input_type VARCHAR(16) NOT NULL, 
	default_value VARCHAR(128) DEFAULT '' NOT NULL, 
	values VARCHAR(4096) DEFAULT '' NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_attribute_specs_input_type CHECK (input_type IN ('checkbox', 'radio', 'number', 'text', 'select')), 
	CONSTRAINT uq_attribute_specs_label_name UNIQUE (label_id, name), 
	FOREIGN KEY(label_id) REFERENCES labels (id) ON DELETE CASCADE
);

CREATE TABLE assets (
	id BIGSERIAL NOT NULL, 
	task_id BIGINT NOT NULL, 
	frame INTEGER NOT NULL, 
	name VARCHAR(1024) NOT NULL, 
	rel_path VARCHAR(1024) DEFAULT '' NOT NULL, 
	sha256 VARCHAR(64) DEFAULT '' NOT NULL, 
	size BIGINT, 
	width INTEGER, 
	height INTEGER, 
	mime VARCHAR(64), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_assets_task_frame UNIQUE (task_id, frame), 
	FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE
);
CREATE INDEX idx_assets_sha256 ON assets (sha256);
CREATE INDEX idx_assets_task ON assets (task_id);

CREATE TABLE labeled_shapes (
	id BIGSERIAL NOT NULL, 
	job_id BIGINT NOT NULL, 
	label_id BIGINT NOT NULL, 
	type VARCHAR(16) NOT NULL, 
	frame INTEGER NOT NULL, 
	group_id INTEGER, 
	source VARCHAR(16) DEFAULT 'manual' NOT NULL, 
	points JSONB DEFAULT '[]' NOT NULL, 
	attributes JSONB DEFAULT '{}' NOT NULL, 
	occluded BOOLEAN DEFAULT 'false' NOT NULL, 
	outside BOOLEAN DEFAULT 'false' NOT NULL, 
	z_order INTEGER DEFAULT '0' NOT NULL, 
	rotation FLOAT DEFAULT '0' NOT NULL, 
	score FLOAT DEFAULT '1' NOT NULL, 
	parent_id BIGINT, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_shapes_type CHECK (type IN ('rectangle', 'polygon', 'polyline', 'points', 'ellipse', 'mask')), 
	CONSTRAINT ck_shapes_source CHECK (source IN ('manual', 'auto', 'semi-auto', 'file', 'consensus')), 
	FOREIGN KEY(job_id) REFERENCES jobs (id) ON DELETE CASCADE, 
	FOREIGN KEY(label_id) REFERENCES labels (id) ON DELETE CASCADE, 
	FOREIGN KEY(parent_id) REFERENCES labeled_shapes (id) ON DELETE SET NULL
);
CREATE INDEX idx_shapes_job_frame ON labeled_shapes (job_id, frame);

CREATE TABLE labeled_tags (
	id BIGSERIAL NOT NULL, 
	job_id BIGINT NOT NULL, 
	label_id BIGINT NOT NULL, 
	frame INTEGER NOT NULL, 
	group_id INTEGER, 
	source VARCHAR(16) DEFAULT 'manual' NOT NULL, 
	attributes JSONB DEFAULT '{}' NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_tags_source CHECK (source IN ('manual', 'auto', 'semi-auto', 'file', 'consensus')), 
	FOREIGN KEY(job_id) REFERENCES jobs (id) ON DELETE CASCADE, 
	FOREIGN KEY(label_id) REFERENCES labels (id) ON DELETE CASCADE
);
CREATE INDEX idx_tags_job_frame ON labeled_tags (job_id, frame);

CREATE TABLE annotation_snapshots (
	id BIGSERIAL NOT NULL, 
	job_id BIGINT NOT NULL, 
	version INTEGER DEFAULT '0' NOT NULL, 
	payload JSONB DEFAULT '{}' NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (job_id), 
	FOREIGN KEY(job_id) REFERENCES jobs (id) ON DELETE CASCADE
);

CREATE TABLE issues (
	id BIGSERIAL NOT NULL, 
	job_id BIGINT NOT NULL, 
	frame INTEGER NOT NULL, 
	position JSONB DEFAULT '[]' NOT NULL, 
	owner_id BIGINT, 
	resolved BOOLEAN DEFAULT 'false' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(job_id) REFERENCES jobs (id) ON DELETE CASCADE, 
	FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX idx_issues_job ON issues (job_id);

CREATE TABLE comments (
	id BIGSERIAL NOT NULL, 
	issue_id BIGINT NOT NULL, 
	owner_id BIGINT, 
	message TEXT DEFAULT '' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(issue_id) REFERENCES issues (id) ON DELETE CASCADE, 
	FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE TABLE webhooks (
	id BIGSERIAL NOT NULL, 
	target_type VARCHAR(16) NOT NULL, 
	target_id BIGINT NOT NULL, 
	url VARCHAR(2048) NOT NULL, 
	secret VARCHAR(255) DEFAULT '' NOT NULL, 
	events JSONB DEFAULT '[]' NOT NULL, 
	is_active BOOLEAN DEFAULT 'true' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_webhooks_target_type CHECK (target_type IN ('project', 'task', 'job'))
);
CREATE INDEX idx_webhooks_target ON webhooks (target_type, target_id);

CREATE TABLE requests (
	id BIGSERIAL NOT NULL, 
	owner_id BIGINT, 
	action VARCHAR(16) NOT NULL, 
	target_type VARCHAR(16) NOT NULL, 
	target_id BIGINT NOT NULL, 
	subresource VARCHAR(16), 
	status VARCHAR(16) DEFAULT 'queued' NOT NULL, 
	progress FLOAT DEFAULT '0' NOT NULL, 
	message TEXT DEFAULT '' NOT NULL, 
	output_path VARCHAR(1024) DEFAULT '' NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE, 
	ended_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_requests_action CHECK (action IN ('autoannotate', 'create', 'import', 'export', 'train')), 
	CONSTRAINT ck_requests_target_type CHECK (target_type IN ('project', 'task', 'job')), 
	CONSTRAINT ck_requests_subresource CHECK (subresource IN ('annotations', 'dataset', 'backup', 'weights')), 
	CONSTRAINT ck_requests_status CHECK (status IN ('queued', 'started', 'finished', 'failed')), 
	FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX idx_requests_owner ON requests (owner_id);

CREATE TABLE datasets (
	id BIGSERIAL NOT NULL, 
	name VARCHAR(256) NOT NULL, 
	source_type VARCHAR(16) NOT NULL, 
	source_id BIGINT NOT NULL, 
	split JSONB DEFAULT '{}' NOT NULL, 
	export_dir VARCHAR(1024) DEFAULT '' NOT NULL, 
	classes JSONB DEFAULT '[]' NOT NULL, 
	image_count INTEGER DEFAULT '0' NOT NULL, 
	status VARCHAR(16) DEFAULT 'queued' NOT NULL, 
	message TEXT DEFAULT '' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_datasets_source_type CHECK (source_type IN ('project', 'task')), 
	CONSTRAINT ck_datasets_status CHECK (status IN ('queued', 'running', 'finished', 'failed'))
);
CREATE INDEX idx_datasets_source ON datasets (source_type, source_id);

CREATE TABLE training_runs (
	id BIGSERIAL NOT NULL, 
	name VARCHAR(256) NOT NULL, 
	project_id BIGINT, 
	dataset_id BIGINT, 
	base_model VARCHAR(128) DEFAULT '' NOT NULL, 
	model_type VARCHAR(16) DEFAULT 'yolo' NOT NULL, 
	config JSONB DEFAULT '{}' NOT NULL, 
	status VARCHAR(16) DEFAULT 'queued' NOT NULL, 
	progress FLOAT DEFAULT '0' NOT NULL, 
	metrics JSONB DEFAULT '{}' NOT NULL, 
	weights_ref VARCHAR(1024) DEFAULT '' NOT NULL, 
	output_dir VARCHAR(1024) DEFAULT '' NOT NULL, 
	message TEXT DEFAULT '' NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE, 
	ended_at TIMESTAMP WITH TIME ZONE, 
	owner_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_training_status CHECK (status IN ('queued', 'running', 'finished', 'failed')), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE, 
	FOREIGN KEY(dataset_id) REFERENCES datasets (id) ON DELETE SET NULL, 
	FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX idx_training_owner ON training_runs (owner_id);
CREATE INDEX idx_training_dataset ON training_runs (dataset_id);
CREATE INDEX idx_training_project ON training_runs (project_id);

CREATE TABLE models (
	id BIGSERIAL NOT NULL, 
	name VARCHAR(128) NOT NULL, 
	model_type VARCHAR(16) DEFAULT 'yolo' NOT NULL, 
	version VARCHAR(32) DEFAULT '1.0.0' NOT NULL, 
	kind VARCHAR(16) DEFAULT 'detector' NOT NULL, 
	source VARCHAR(16) DEFAULT 'builtin' NOT NULL, 
	training_run_id BIGINT, 
	status VARCHAR(16) DEFAULT 'ready' NOT NULL, 
	metrics JSONB DEFAULT '{}' NOT NULL, 
	family VARCHAR(64) DEFAULT '' NOT NULL, 
	labels JSONB DEFAULT '[]' NOT NULL, 
	weights_ref VARCHAR(1024) DEFAULT '' NOT NULL, 
	cover VARCHAR(1024) DEFAULT '' NOT NULL, 
	owner_id BIGINT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_models_type CHECK (model_type IN ('yolo', 'sam')), 
	CONSTRAINT ck_models_kind CHECK (kind IN ('detector', 'interactor')), 
	CONSTRAINT ck_models_source CHECK (source IN ('builtin', 'training', 'import')), 
	CONSTRAINT ck_models_status CHECK (status IN ('ready', 'training', 'failed')), 
	FOREIGN KEY(training_run_id) REFERENCES training_runs (id) ON DELETE SET NULL, 
	FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL
);
CREATE INDEX idx_models_training_run ON models (training_run_id);

