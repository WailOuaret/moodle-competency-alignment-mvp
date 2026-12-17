<?php
// This file is part of Moodle - https://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// Moodle is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with Moodle.  If not, see <https://www.gnu.org/licenses/>.

namespace local_compalign\service;

use advanced_testcase;
use GuzzleHttp\Psr7\Request;
use local_compalign\fixtures\environment;
use local_compalign\fixtures\service_stub;
use PHPUnit\Framework\Attributes\CoversClass;

require_once(__DIR__ . '/fixtures/fake_transport.php');
require_once(__DIR__ . '/fixtures/service_stub.php');
require_once(__DIR__ . '/fixtures/environment.php');

/**
 * Tests for the analysis job states: abandoned runs, late answers and final states.
 *
 * @package    local_compalign
 * @category   test
 * @copyright  2026 Wail Ouaret
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[CoversClass(analysis_manager::class)]
final class job_state_test extends advanced_testcase {
    use environment;

    /**
     * A run older than the time budget is released, recorded as abandoned, and a new request can be queued.
     */
    public function test_a_stale_running_analysis_is_released(): void {
        global $DB;

        $this->resetAfterTest();
        $environment = $this->create_environment();
        $manager = $this->create_manager();
        $requested = $manager->request_analysis($environment['cm'], (int) $environment['teacher']->id);
        $id = (int) $requested['analysis']->id;
        $DB->update_record('local_compalign_analysis', (object) [
            'id' => $id,
            'status' => analysis_manager::STATUS_RUNNING,
            'timestarted' => time() - analysis_manager::stale_after() - 5,
        ]);

        $this->assertNull($manager->find_active((int) $environment['cm']->id));
        $record = $DB->get_record('local_compalign_analysis', ['id' => $id]);
        $this->assertSame(analysis_manager::STATUS_FAILED, $record->status);
        $this->assertSame('abandoned', $record->errorcode);

        $again = $manager->request_analysis($environment['cm'], (int) $environment['teacher']->id, true);
        $this->assertSame(analysis_manager::OUTCOME_QUEUED, $again['outcome']);
        $this->assertNotEquals($id, (int) $again['analysis']->id);
    }

    /**
     * A run inside the time budget is still reported as the active one.
     */
    public function test_a_recent_running_analysis_stays_active(): void {
        global $DB;

        $this->resetAfterTest();
        $environment = $this->create_environment();
        $manager = $this->create_manager();
        $requested = $manager->request_analysis($environment['cm'], (int) $environment['teacher']->id);
        $id = (int) $requested['analysis']->id;
        $DB->update_record('local_compalign_analysis', (object) [
            'id' => $id,
            'status' => analysis_manager::STATUS_RUNNING,
            'timestarted' => time(),
        ]);

        $active = $manager->find_active((int) $environment['cm']->id);
        $this->assertNotNull($active);
        $this->assertEquals($id, $active->id);
        $again = $manager->request_analysis($environment['cm'], (int) $environment['teacher']->id, true);
        $this->assertSame(analysis_manager::OUTCOME_ACTIVE, $again['outcome']);
    }

    /**
     * The time budget follows the configured request timeout.
     */
    public function test_the_time_budget_follows_the_request_timeout(): void {
        $this->resetAfterTest();
        set_config('requesttimeout', 300, 'local_compalign');
        $this->assertSame(300 + analysis_manager::STALE_MARGIN, analysis_manager::stale_after());
        unset_config('requesttimeout', 'local_compalign');
        $this->assertSame(alignment_client::DEFAULT_TIMEOUT + analysis_manager::STALE_MARGIN, analysis_manager::stale_after());
    }

    /**
     * An answer that arrives after the analysis was reclaimed is discarded: no suggestion, no evidence, state unchanged.
     */
    public function test_a_late_answer_never_overwrites_a_reclaimed_analysis(): void {
        global $DB;

        $this->resetAfterTest();
        $environment = $this->create_environment();
        $late = static function (Request $request) {
            global $DB;
            // While the service is still working, the run is reclaimed as abandoned.
            $DB->set_field('local_compalign_analysis', 'status', analysis_manager::STATUS_FAILED, []);
            $DB->set_field('local_compalign_analysis', 'errorcode', 'abandoned', []);

            return service_stub::json(200, service_stub::analysis(json_decode((string) $request->getBody(), true)));
        };
        $manager = $this->create_manager([$late]);
        $requested = $manager->request_analysis($environment['cm'], (int) $environment['teacher']->id);
        $this->expectOutputRegex('/late result for analysis ' . $requested['analysis']->id . ' discarded/');
        $manager->run((int) $requested['analysis']->id);

        $record = $DB->get_record('local_compalign_analysis', ['id' => $requested['analysis']->id]);
        $this->assertSame(analysis_manager::STATUS_FAILED, $record->status);
        $this->assertSame('abandoned', $record->errorcode);
        $this->assertSame(0, $DB->count_records('local_compalign_sugg'));
        $this->assertSame(0, $DB->count_records('local_compalign_evidence'));
    }

    /**
     * A failure never overwrites a completed analysis.
     */
    public function test_a_failure_never_overwrites_a_completed_analysis(): void {
        global $DB;

        $this->resetAfterTest();
        $environment = $this->create_environment();
        $made = $this->create_completed_analysis($environment);
        $fail = new \ReflectionMethod(analysis_manager::class, 'fail');
        $fail->invoke(new analysis_manager(), $made['analysis'], 'backend_unavailable', 'late failure');

        $record = $DB->get_record('local_compalign_analysis', ['id' => $made['analysis']->id]);
        $this->assertSame(analysis_manager::STATUS_COMPLETED, $record->status);
        $this->assertNull($record->errorcode);
    }

    /**
     * A teacher whose analyse capability is revoked while the job waits gets no analysis: the job fails before reading or sending.
     */
    public function test_a_capability_revoked_while_queued_stops_the_job(): void {
        global $DB;

        $this->resetAfterTest();
        $environment = $this->create_environment();
        $transports = [];
        $manager = new analysis_manager(function () use (&$transports) {
            return service_stub::client([service_stub::answer_analysis()], $transports[]);
        });
        $requested = $manager->request_analysis($environment['cm'], (int) $environment['teacher']->id);

        // While the job waits in the queue, the teacher loses the right to analyse this resource.
        $roleid = $DB->get_field('role', 'id', ['shortname' => 'editingteacher'], MUST_EXIST);
        assign_capability('local/compalign:analyse', CAP_PROHIBIT, $roleid, \context_module::instance($environment['cm']->id)->id, true);
        accesslib_clear_all_caches_for_unit_testing();

        $manager->run((int) $requested['analysis']->id);

        $record = $DB->get_record('local_compalign_analysis', ['id' => $requested['analysis']->id]);
        $this->assertSame(analysis_manager::STATUS_FAILED, $record->status);
        $this->assertSame('permission_revoked', $record->errorcode);
        foreach ($transports as $transport) {
            $this->assertSame([], $transport->requests, 'Nothing may be sent for a revoked request.');
        }
        $this->assertSame(0, $DB->count_records('local_compalign_sugg'));
    }


    /**
     * A queued analysis that another runner already claimed is not run a second time.
     */
    public function test_a_claimed_analysis_is_not_run_again(): void {
        global $DB;

        $this->resetAfterTest();
        $environment = $this->create_environment();
        $transports = [];
        $manager = new analysis_manager(function () use (&$transports) {
            return service_stub::client([service_stub::answer_analysis()], $transports[]);
        });
        $requested = $manager->request_analysis($environment['cm'], (int) $environment['teacher']->id);
        $DB->set_field('local_compalign_analysis', 'status', analysis_manager::STATUS_RUNNING, ['id' => $requested['analysis']->id]);
        $DB->set_field('local_compalign_analysis', 'timestarted', time(), ['id' => $requested['analysis']->id]);

        $manager->run((int) $requested['analysis']->id);

        foreach ($transports as $transport) {
            $this->assertSame([], $transport->requests);
        }
        $this->assertSame(analysis_manager::STATUS_RUNNING,
            $DB->get_field('local_compalign_analysis', 'status', ['id' => $requested['analysis']->id]));
    }
}
