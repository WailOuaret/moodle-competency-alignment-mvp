@local_compalign @javascript
Feature: Teacher-facing navigation and permission boundaries
  These scenarios exercise navigation and role boundaries.
  Full accept/reject persistence with seeded suggestions is covered by
  PHPUnit (review_manager / relationship_index / writeback_official_table_guard).
  Gate F remains PARTIAL until a seeded-analysis Behat scenario passes end-to-end.

  Background:
    Given the following "users" exist:
      | username  | firstname | lastname | email          |
      | teacher1  | T         | One      | t1@example.com |
      | student1  | S         | One      | s1@example.com |
    And the following "courses" exist:
      | fullname        | shortname |
      | CompAlign Behat | CA1       |
    And the following "course enrolments" exist:
      | user     | course | role           |
      | teacher1 | CA1            | editingteacher |
      | student1 | CA1            | student        |
    And the local_compalign writeback setting is disabled

  Scenario: Admin can open plugin settings (smoke)
    Given I log in as "admin"
    When I navigate to "Plugins > Local plugins > Competency Alignment Assistant" in site administration
    Then I should see "Competency"

  Scenario: Student cannot open site plugin administration for local_compalign
    Given I log in as "student1"
    When I am on site homepage
    Then I should not see "Competency Alignment Assistant"
