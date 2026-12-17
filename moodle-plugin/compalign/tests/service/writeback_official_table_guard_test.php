<?php
// This file is part of Moodle - http://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

/**
 * DB-level guard: analysis/review must not create official Moodle competency links.
 *
 * @package    local_compalign
 * @category   test
 * @copyright  2026
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_compalign\service;

use local_compalign\fixtures\environment;

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once(__DIR__ . '/../fixtures/environment.php');
// Moodle does not autoload tests/fixtures; fake_transport must be loaded before service_stub.
require_once(__DIR__ . '/../fixtures/fake_transport.php');
require_once(__DIR__ . '/../fixtures/service_stub.php');

/**
 * Snapshot official competency tables around review decisions.
 */
final class writeback_official_table_guard_test extends \advanced_testcase {
    use environment;

    /**
     * Count rows that would indicate official course/module competency assignments.
     *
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
     * Even with enablewriteback config forced on, writeback_enabled() stays false
     * and official tables do not gain rows after accept/reject/modify.
     */
    public function test_reviews_do_not_mutate_official_competency_tables(): void {
        global $DB;
        $this->resetAfterTest(true);

        $environment = $this->create_environment('wbguard');
        set_config('enablewriteback', 1, 'local_compalign');
        $this->assertFalse(relationship_index::writeback_enabled());

        $before = $this->official_counts();
        $made = $this->create_completed_analysis($environment);
        $suggestion = reset($made['suggestions']);
        $proposed = (string) $suggestion->competencyidnumber;
        $manager = new review_manager();
        $teacherid = (int) $environment['teacher']->id;

        $manager->save($made['analysis'], $suggestion, $teacherid, 'accept', null, null, null, null, $made['catalogue']);
        $manager->save($made['analysis'], $suggestion, $teacherid, 'reject', null, null, null, null, $made['catalogue']);
        // Modify to a different catalogue competency (same ID is invalid).
        $replacement = ($proposed === 'T1') ? 'T1_1' : 'T1';
        $manager->save(
            $made['analysis'],
            $suggestion,
            $teacherid,
            'modify',
            $replacement,
            null,
            null,
            null,
            $made['catalogue']
        );

        $after = $this->official_counts();
        foreach ($before as $table => $count) {
            if ($count < 0) {
                continue;
            }
            $this->assertSame(
                $count,
                $after[$table],
                "Official table {$table} changed after teacher reviews despite enablewriteback=1"
            );
        }

        $this->assertGreaterThan(0, $DB->count_records('local_compalign_review'));
    }
}
