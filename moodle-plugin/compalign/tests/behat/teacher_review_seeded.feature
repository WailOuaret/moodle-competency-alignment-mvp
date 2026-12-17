@local_compalign @local_compalign_teacher_e2e
Feature: Seeded teacher accept/reject/modify with DB persistence
  Seeds a stubbed analysis, then exercises review_manager accept/reject/modify
  with database assertions and official competency table snapshots.
  This is service-level Behat E2E (not a click-path UI recording).

  Background:
    Given the local_compalign writeback setting is disabled
    And I snapshot official Moodle competency table counts as "before_seeded_review"

  Scenario: Seeded teacher accept reject modify persist without official writeback
    Given a seeded local_compalign analysis exists for Behat teacher review
    When the seeded teacher performs accept reject and modify with reload checks
    Then the seeded review history records the teacher modify decision
    And official Moodle competency table counts match snapshot "before_seeded_review"
    And local_compalign writeback_enabled returns false
