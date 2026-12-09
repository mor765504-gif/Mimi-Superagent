-- University University Malaysia S2 2026: mid-semester break Mon 21 - Sun 27 Sep 2026,
-- Week 9 starts Mon 28 Sep (confirmed by the student 2026-09-23, and MKW1120's
-- announcement "FRIDAY, 2 OCTOBER (WEEK 9)"). 012 seeded weeks 9-12 as
-- 'assumed_contiguous' with no break, so from 21 Sep the calendar ran one week
-- ahead: the brief and the attendance watcher looked for Week 10 codes during
-- Week 9. Shift weeks 9-12 by one week. Idempotent.
UPDATE teaching_weeks
   SET starts_on = DATE '2026-09-28' + (week - 9) * 7,
       ends_on   = DATE '2026-09-28' + (week - 9) * 7 + 6,
       source    = 'student_confirmed_2026-09-23'
 WHERE teaching_period = 'S2 2026' AND week BETWEEN 9 AND 12;
