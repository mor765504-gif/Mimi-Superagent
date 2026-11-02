-- v15: day-level planning (day_plans). Planner assigns work to local dates, not clock times.
CREATE TABLE day_plans (
    plan_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    plan_date TEXT NOT NULL CHECK (length(plan_date) = 10 AND plan_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    minutes INTEGER NOT NULL CHECK (minutes >= 30 AND minutes % 30 = 0),
    status TEXT NOT NULL CHECK (status IN ('planned', 'locked', 'done', 'moved')),
    plan_run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX day_plans_date_status ON day_plans (plan_date, status);
CREATE INDEX day_plans_task ON day_plans (task_id, status);
