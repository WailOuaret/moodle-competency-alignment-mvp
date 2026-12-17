@local_compalign
Feature: Official competency write-back remains disabled
  Official Moodle competency assignment tables must not gain rows when
  research write-back is disabled. A config-flag check alone is insufficient;
  this feature also snapshots table counts.

  Scenario: Config flag is off and writeback helper reports disabled
    Given the local_compalign writeback setting is disabled
    Then official Moodle competency assignments are not created automatically
    And local_compalign writeback_enabled returns false

  Scenario: Official competency table counts are unchanged after forced config on
    Given I snapshot official Moodle competency table counts as "before"
    And the local_compalign writeback setting is disabled
    # Force the config to ON to prove the hard-coded guard still blocks writeback.
    And I set the local_compalign writeback setting to enabled
    Then local_compalign writeback_enabled returns false
    And official Moodle competency table counts match snapshot "before"
