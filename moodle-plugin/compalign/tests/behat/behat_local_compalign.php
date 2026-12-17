<?php
// This file is part of Moodle - http://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

/**
 * Behat steps for local_compalign.
 *
 * @package    local_compalign
 * @category   test
 * @copyright  2026
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

require_once(__DIR__ . '/../../../../lib/behat/behat_base.php');
require_once(__DIR__ . '/../fixtures/fake_transport.php');
require_once(__DIR__ . '/../fixtures/service_stub.php');
require_once(__DIR__ . '/../fixtures/environment.php');

use Behat\Step\Given;
use Behat\Step\Then;
use Behat\Step\When;
use local_compalign\fixtures\environment;
use local_compalign\fixtures\service_stub;
use local_compalign\service\analysis_manager;
use local_compalign\service\competency_catalogue;
use local_compalign\service\relationship_index;
use local_compalign\service\review_manager;

/**
 * Behat context for local_compalign.
 */
class behat_local_compalign extends behat_base {
    use environment;

    /** @var array<string,array<string,int>> */
    private static array $snapshots = [];

    /** @var array<string,mixed>|null */
    private static ?array $seeded = null;

    /**
     * Ensure official write-back stays disabled for research.
     *
     * @Given the local_compalign writeback setting is disabled
     */
    public function the_local_compalign_writeback_setting_is_disabled(): void {
        set_config('enablewriteback', 0, 'local_compalign');
        set_config('writeback', 0, 'local_compalign');
        set_config('autoassign', 0, 'local_compalign');
    }

    /**
     * Force the config flag on (used to prove hard-coded guard).
     *
     * @Given I set the local_compalign writeback setting to enabled
     */
    public function i_set_the_local_compalign_writeback_setting_to_enabled(): void {
        set_config('enablewriteback', 1, 'local_compalign');
    }

    /**
     * Assert research mode helper reports writeback disabled.
     *
     * @Then official Moodle competency assignments are not created automatically
     */
    public function official_moodle_competency_assignments_are_not_created_automatically(): void {
        $enabled = (int) get_config('local_compalign', 'enablewriteback');
        if ($enabled === 1 && relationship_index::writeback_enabled()) {
            throw new Exception('Write-back helper is enabled while research mode requires it off.');
        }
        if (relationship_index::writeback_enabled()) {
            throw new Exception('local_compalign writeback_enabled() returned true; expected false.');
        }
    }

    /**
     * @Then local_compalign writeback_enabled returns false
     */
    public function local_compalign_writeback_enabled_returns_false(): void {
        if (relationship_index::writeback_enabled()) {
            throw new Exception('Expected relationship_index::writeback_enabled() === false');
        }
    }

    /**
     * Snapshot official competency-related table counts.
     *
     * @Given I snapshot official Moodle competency table counts as :label
     * @param string $label Snapshot name.
     */
    public function i_snapshot_official_moodle_competency_table_counts_as(string $label): void {
        self::$snapshots[$label] = $this->official_counts();
    }

    /**
     * @Then official Moodle competency table counts match snapshot :label
     * @param string $label Snapshot name.
     */
    public function official_moodle_competency_table_counts_match_snapshot(string $label): void {
        if (!isset(self::$snapshots[$label])) {
            throw new Exception('Missing snapshot ' . $label);
        }
        $now = $this->official_counts();
        foreach (self::$snapshots[$label] as $table => $count) {
            if ($count < 0) {
                continue;
            }
            if ($now[$table] !== $count) {
                throw new Exception(
                    "Table {$table} changed: before={$count} after={$now[$table]}"
                );
            }
        }
    }

    /**
     * @return array<string,int>
     */
    private function official_counts(): array {
        global $DB;
        $counts = [];
        foreach ([
            'competency_coursecomp',
            'competency_modulecomp',
            'competency_usercomp',
            'competency_plancomp',
        ] as $table) {
            if ($DB->get_manager()->table_exists($table)) {
                $counts[$table] = (int) $DB->count_records($table);
            } else {
                $counts[$table] = -1;
            }
        }
        return $counts;
    }

    /**
     * Seed a completed analysis with stub transport (no live Ollama).
     *
     * @Given a seeded local_compalign analysis exists for Behat teacher review
     */
    public function a_seeded_local_compalign_analysis_exists_for_behat_teacher_review(): void {
        $this->the_local_compalign_writeback_setting_is_disabled();
        $environment = $this->create_environment('_behat');
        $made = $this->create_completed_analysis($environment);
        self::$seeded = [
            'environment' => $environment,
            'analysis' => $made['analysis'],
            'suggestions' => $made['suggestions'],
            'catalogue' => $made['catalogue'],
        ];
    }

    /**
     * Teacher accept/reject/modify via service API with DB persistence checks.
     *
     * @When the seeded teacher performs accept reject and modify with reload checks
     */
    public function the_seeded_teacher_performs_accept_reject_and_modify_with_reload_checks(): void {
        global $DB;
        if (self::$seeded === null) {
            throw new Exception('No seeded analysis; run the Given step first.');
        }
        $env = self::$seeded['environment'];
        $analysis = self::$seeded['analysis'];
        $suggestion = reset(self::$seeded['suggestions']);
        $catalogue = self::$seeded['catalogue'];
        $teacherid = (int) $env['teacher']->id;
        $manager = new review_manager();
        $proposed = (string) $suggestion->competencyidnumber;

        $manager->save($analysis, $suggestion, $teacherid, 'accept', null, null, null, null, $catalogue);
        $row = $this->latest_review((int) $suggestion->id, $teacherid);
        if ((string) $row->decision !== 'accept') {
            throw new Exception('Accept decision not persisted');
        }

        $manager->save($analysis, $suggestion, $teacherid, 'reject', null, null, null, null, $catalogue);
        $row = $this->latest_review((int) $suggestion->id, $teacherid);
        if ((string) $row->decision !== 'reject') {
            throw new Exception('Reject decision not persisted');
        }

        $replacement = ($proposed === 'T1') ? 'T1_1' : 'T1';
        $manager->save($analysis, $suggestion, $teacherid, 'modify', $replacement, null, null, null, $catalogue);
        $row = $this->latest_review((int) $suggestion->id, $teacherid);
        if ((string) $row->decision !== 'modify') {
            throw new Exception('Modify decision not persisted');
        }
        self::$seeded['last_decision'] = (string) $row->decision;
        self::$seeded['userid'] = (int) $row->userid;
        self::$seeded['revision_count'] = (int) $DB->count_records(
            'local_compalign_review',
            ['suggestionid' => $suggestion->id, 'userid' => $teacherid]
        );
    }

    /**
     * @Then the seeded review history records the teacher modify decision
     */
    public function the_seeded_review_history_records_the_teacher_modify_decision(): void {
        if (self::$seeded === null || empty(self::$seeded['last_decision'])) {
            throw new Exception('Missing seeded review outcome');
        }
        if (self::$seeded['last_decision'] !== 'modify') {
            throw new Exception('Expected final decision modify, got ' . self::$seeded['last_decision']);
        }
        if ((int) self::$seeded['userid'] !== (int) self::$seeded['environment']['teacher']->id) {
            throw new Exception('Reviewer id mismatch');
        }
        if ((int) (self::$seeded['revision_count'] ?? 0) < 3) {
            throw new Exception('Expected append-only accept/reject/modify revisions');
        }
    }

    /**
     * Latest review revision for suggestion/user.
     */
    private function latest_review(int $suggestionid, int $userid): \stdClass {
        global $DB;
        $records = $DB->get_records(
            'local_compalign_review',
            ['suggestionid' => $suggestionid, 'userid' => $userid],
            'revision DESC',
            '*',
            0,
            1
        );
        if (!$records) {
            throw new Exception('No review row persisted');
        }
        return reset($records);
    }

    /**
     * Align Behat login password with username (Moodle Behat convention).
     *
     * @Given the seeded local_compalign teacher password matches Behat login
     */
    public function the_seeded_local_compalign_teacher_password_matches_behat_login(): void {
        if (self::$seeded === null) {
            throw new Exception('No seeded analysis');
        }
        $teacher = self::$seeded['environment']['teacher'];
        update_internal_user_password($teacher, $teacher->username);
        $student = self::$seeded['environment']['student'];
        update_internal_user_password($student, $student->username);
    }

    /**
     * @When I log in as the seeded local_compalign teacher
     */
    public function i_log_in_as_the_seeded_local_compalign_teacher(): void {
        if (self::$seeded === null) {
            throw new Exception('No seeded analysis');
        }
        $username = self::$seeded['environment']['teacher']->username;
        $this->execute('behat_auth::i_log_in_as', [$username]);
    }

    /**
     * @When I log in as the seeded local_compalign student
     */
    public function i_log_in_as_the_seeded_local_compalign_student(): void {
        if (self::$seeded === null) {
            throw new Exception('No seeded analysis');
        }
        $username = self::$seeded['environment']['student']->username;
        $this->execute('behat_auth::i_log_in_as', [$username]);
    }

    /**
     * @When I open the seeded local_compalign review page in the browser
     */
    public function i_open_the_seeded_local_compalign_review_page_in_the_browser(): void {
        if (self::$seeded === null) {
            throw new Exception('No seeded analysis');
        }
        $cmid = (int) self::$seeded['environment']['cm']->id;
        $path = '/local/compalign/review.php?cmid=' . $cmid;
        $this->execute('behat_general::i_visit', [$path]);
    }

    /**
     * Click a decision radio and press Save decision (real browser UI).
     *
     * @When I choose the review decision :decision and save in the browser
     * @param string $decision accept|reject|modify
     */
    public function i_choose_the_review_decision_and_save_in_the_browser(string $decision): void {
        $decision = strtolower(trim($decision));
        $labels = [
            'accept' => get_string('accept', 'local_compalign'),
            'reject' => get_string('reject', 'local_compalign'),
            'modify' => get_string('modify', 'local_compalign'),
        ];
        if (!isset($labels[$decision])) {
            throw new Exception('Unknown decision ' . $decision);
        }
        // Click the visible radio label text on the review form.
        $this->execute('behat_general::i_click_on', [$labels[$decision], 'radio']);
        if ($decision === 'modify') {
            $suggestion = reset(self::$seeded['suggestions']);
            $proposed = (string) $suggestion->competencyidnumber;
            $replacement = ($proposed === 'T1') ? 'T1_1' : 'T1';
            // Select by option value (idnumber).
            $this->execute('behat_forms::i_set_the_field_to', [
                get_string('finalcompetency', 'local_compalign'),
                $replacement,
            ]);
        }
        $this->execute('behat_forms::press_button', [get_string('savedecision', 'local_compalign')]);
    }

    /**
     * Student must lack view/review caps on the seeded module (access.php archetypes).
     * Visiting review.php as student raises required_capability_exception; Behat treats that
     * exception page as a hard step failure, so this asserts capabilities instead of the HTML.
     *
     * @Then the seeded student lacks local_compalign view and review capabilities
     */
    public function the_seeded_student_lacks_local_compalign_view_and_review_capabilities(): void {
        if (self::$seeded === null) {
            throw new Exception('No seeded analysis');
        }
        $env = self::$seeded['environment'];
        $context = \context_module::instance((int) $env['cm']->id);
        $this->setUser($env['student']);
        if (has_capability('local/compalign:view', $context, $env['student'], false)) {
            throw new Exception('Student unexpectedly has local/compalign:view');
        }
        if (has_capability('local/compalign:review', $context, $env['student'], false)) {
            throw new Exception('Student unexpectedly has local/compalign:review');
        }
    }

    /**
     * @Then the browser review history has accept reject and modify revisions
     */
    public function the_browser_review_history_has_accept_reject_and_modify_revisions(): void {
        global $DB;
        if (self::$seeded === null) {
            throw new Exception('No seeded analysis');
        }
        $suggestion = reset(self::$seeded['suggestions']);
        $teacherid = (int) self::$seeded['environment']['teacher']->id;
        $rows = $DB->get_records(
            'local_compalign_review',
            ['suggestionid' => (int) $suggestion->id, 'userid' => $teacherid],
            'revision ASC'
        );
        $decisions = array_values(array_map(static fn($r) => (string) $r->decision, $rows));
        if (count($decisions) < 3) {
            throw new Exception('Expected >=3 review revisions, got ' . count($decisions) . ': ' . implode(',', $decisions));
        }
        if (!in_array('accept', $decisions, true) || !in_array('reject', $decisions, true) || !in_array('modify', $decisions, true)) {
            throw new Exception('Missing accept/reject/modify among ' . implode(',', $decisions));
        }
        $latest = end($rows);
        if ((string) $latest->decision !== 'modify') {
            throw new Exception('Latest decision should be modify, got ' . $latest->decision);
        }
        self::$seeded['last_decision'] = 'modify';
        self::$seeded['userid'] = $teacherid;
        self::$seeded['revision_count'] = count($rows);
        self::$seeded['browser_click_path'] = true;
    }

    /**
     * Required by environment trait for data generators in Behat.
     */
    public function getDataGenerator() {
        return testing_util::get_data_generator();
    }

    /**
     * Required by environment trait.
     */
    public function setUser($user): void {
        \core\session\manager::set_user($user);
    }
}
