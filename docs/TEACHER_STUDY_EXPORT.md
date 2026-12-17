# Study export

The export is `local/compalign/export.php`. It requires `local/compalign:viewallreviews` at system level.

Formats: `format=csv` (default) and `format=json`.

Filters: `courseid`, `resourcetype`, `participant` (for example `T001`), `from` and `to` as Unix timestamps.

The participant column is the Moodle id number when it looks like `T001`. Otherwise it is `participant-` plus a short keyed hash. Names, emails and raw user ids are not exported.

A review comment is exported. A teacher can type a name into that box, so treat the file as personal data even though the other columns are pseudonymised.

The export does not include passwords, addresses, session data, service tokens or model credentials.

Release 0.3.1 adds three columns. Existing columns keep their meaning.

| Column | Meaning |
|---|---|
| `relationship_source` | `MODEL_ACCEPTED`, `MODEL_MODIFIED`, or `TEACHER_ADDED`. Empty when the latest decision is a rejection. A rejection is not a relationship. |
| `relationship_status` | `current` when the resource still matches the reviewed version, `stale` when it has changed, `removed` when the teacher withdrew an added competency. Empty for a rejection. |
| `teacher_evidence` | The quotation supplied with a teacher-added competency. Empty when the teacher gave none, and empty on model-review rows. |

Teacher-added rows use the same file. Their `decision` is empty, because they are not an accept, reject or modify of a model suggestion. `final_competency` is the competency the teacher added. `resource_id`, `resource_type`, `resource_hash`, `participant_id` and `review_time` (the time it was added) are filled. A removed addition stays in the file with status `removed`.

Development rows and teacher-study rows live in the same tables. Filter by course and by time so a development course is not mixed into the study file. The 0.2.0 Page pilot was not upgraded to this export.

## Software versions during the study

To tell which version a teacher used, compare `review_time` (UTC) with this
timeline. Every update changed display only. The review form (Accept, Reject,
Modify), the model suggestions and the stored data were not changed by any 0.3.1
build, and every existing study row was verified unchanged after each update.

| From (UTC) | Release | Commit | What teachers saw change |
|---|---|---|---|
| before 2026-10-08 13:23 | 0.3.0 | last image `g013c4c986e21` | — teacher01's two reviews (2026-10-07 08:07) were made here |
| 2026-10-08 13:23 | 0.3.1 | `048fbf9` | Competencies tab, Add competency, Show in source, new export columns |
| 2026-10-08 18:15 | 0.3.1 | `db1b859` | Competencies tab: a decided model proposal reads Accepted / Rejected / Modified to X instead of "Not reviewed" |
| 2026-10-08 19:23:48 | 0.3.1 | `a215426` | Competencies table labelled on phones; Add competency starts with nothing chosen |

The site was unavailable while each update swapped containers. For the last
update that was 19:23:11–19:23:47 UTC, so no review can fall inside it.
