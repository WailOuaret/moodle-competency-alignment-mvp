@local_compalign @local_compalign_browser_ui @javascript
Feature: Teacher browser click-path accept/reject/modify
  Seeds analysis data, then a synthetic teacher uses the real review.php UI
  in Firefox (Selenium) to click Accept, Reject and Modify, save each time,
  and assert plugin review rows. Official competency tables must stay unchanged.
  This is distinct from service-seeded teacher_review_seeded.feature.

  Background:
    Given the local_compalign writeback setting is disabled
    And I snapshot official Moodle competency table counts as "before_browser_review"
    And a seeded local_compalign analysis exists for Behat teacher review
    And the seeded local_compalign teacher password matches Behat login

  Scenario: Teacher clicks Accept Reject Modify on review page
    When I log in as the seeded local_compalign teacher
    And I open the seeded local_compalign review page in the browser
    And I choose the review decision "accept" and save in the browser
    And I open the seeded local_compalign review page in the browser
    And I choose the review decision "reject" and save in the browser
    And I open the seeded local_compalign review page in the browser
    And I choose the review decision "modify" and save in the browser
    Then the browser review history has accept reject and modify revisions
    And official Moodle competency table counts match snapshot "before_browser_review"
    And local_compalign writeback_enabled returns false

  Scenario: Seeded student lacks review capabilities
    When I log in as the seeded local_compalign student
    Then the seeded student lacks local_compalign view and review capabilities
