ALTER TABLE approvals ADD COLUMN context TEXT NOT NULL DEFAULT '{}';

-- Refresh legacy pending approvals against the stored plan on the next tick.
UPDATE cases
SET plan_revision = COALESCE((SELECT MAX(p.revision) FROM plans p WHERE p.case_id = cases.case_id),
                             plan_revision)
WHERE case_id IN (
    SELECT a.case_id FROM approvals a JOIN tasks t ON t.task_id=a.task_id
    WHERE a.decision IS NULL AND t.state='waiting' AND t.wait_reason='approval'
);

UPDATE tasks
SET state='ready', wait_reason=NULL, wait_detail=NULL, next_attempt_at=NULL, version=version+1
WHERE state='waiting' AND wait_reason='approval'
   AND task_id IN (SELECT task_id FROM approvals WHERE decision IS NULL);
