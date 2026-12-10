from tests.base import ScenarioCase


class BusinessTests(ScenarioCase):
    """Supplement editions repair at most one shift's worth of owed reports."""

    def prepare(self):
        # Withdraw the seeded report: its terms remain posted in ``base`` and
        # must be cleared in the supplement edition.
        self.call('withdraw-report', {'report': 'report9', 'revision': 1}, role='admin')
        self.call('append-change', {
            'change': 'erase', 'report': 'report9', 'revision': 2, 'action': 'remove',
        })
        # A newly released report in a fresh room, waiting for its terms.
        self.call('register-room', {
            'room': 'brass', 'centre': 'hall-west', 'volume': 30, 'max_db': 55, 'wall': 'brick',
        }, role='admin')
        self.call('record-report', {
            'report': 'report10', 'room': 'brass', 'reading': 48, 'inspector': 'Ayla',
            'month': 3, 'remarks': 'bright trumpet hall',
        })
        self.call('append-change', {
            'change': 'post10', 'report': 'report10', 'revision': 1, 'action': 'upsert',
        })

    def build(self, generation='supplement', through=3, capacity=None):
        body = {'generation': generation, 'parent': 'base', 'through': through}
        if capacity is not None:
            body['capacity'] = capacity
        return self.call('build-supplement', body, role='admin')

    def test_backlog_lists_owed_reports(self):
        self.prepare()
        response = self.call('repair-backlog', {}, role='viewer')
        self.assertEqual(response['generation'], 'base')
        self.assertEqual(response['owed'], ['report10', 'report9'])

    def test_supplement_covers_both_sides_of_work(self):
        self.prepare()
        response = self.build()
        self.assertEqual(response['repaired_count'], 2)
        self.assertEqual(response['repaired_obsolete_terms'], 3)
        self.assertEqual(response['repaired_added_terms'], 3)
        self.assertEqual([item['report'] for item in response['repaired']], ['report9', 'report10'])
        self.assertEqual(response['owed_count'], 0)

    def test_terms_report_clears_only_obsolete_terms(self):
        self.prepare()
        self.build()
        listing = self.call('report-repair-list', {'generation': 'supplement', 'report': 'report9'},
                            role='viewer')
        self.assertEqual(listing['count'], 1)
        entry = listing['records'][0]
        self.assertEqual(entry['kind'], 'remove')
        self.assertEqual(entry['obsolete_terms'], 3)
        self.assertEqual(entry['added_terms'], 0)
        self.assertEqual([term['action'] for term in entry['terms']], ['remove'] * 3)

    def test_postings_follow_the_repair(self):
        self.prepare()
        self.build()
        cleared = self.call('report-posting-list',
                            {'generation': 'supplement', 'report': 'report9'}, role='viewer')
        self.assertEqual(cleared['count'], 0)
        posted = self.call('report-posting-list',
                           {'generation': 'supplement', 'report': 'report10'}, role='viewer')
        self.assertEqual(posted['count'], 3)

    def test_capacity_respects_three_reports(self):
        self.prepare()
        self.call('register-room', {
            'room': 'cello', 'centre': 'hall-west', 'volume': 30, 'max_db': 55, 'wall': 'brick',
        }, role='admin')
        self.call('record-report', {
            'report': 'report11', 'room': 'cello', 'reading': 45, 'inspector': 'Ayla',
            'month': 1, 'remarks': 'warm cello room',
        })
        self.call('append-change', {
            'change': 'post11', 'report': 'report11', 'revision': 1, 'action': 'upsert',
        })
        # Three owed reports, one shift repairs three.
        response = self.build(through=4)
        self.assertEqual(response['repaired_count'], 3)
        self.assertEqual(response['owed_count'], 0)

    def test_capacity_leaves_remainder_owed(self):
        self.prepare()
        self.call('register-room', {
            'room': 'cello', 'centre': 'hall-west', 'volume': 30, 'max_db': 55, 'wall': 'brick',
        }, role='admin')
        self.call('record-report', {
            'report': 'report11', 'room': 'cello', 'reading': 45, 'inspector': 'Ayla',
            'month': 1, 'remarks': 'warm cello room',
        })
        self.call('append-change', {
            'change': 'post11', 'report': 'report11', 'revision': 1, 'action': 'upsert',
        })
        response = self.build(through=4, capacity=2)
        self.assertEqual(response['repaired_count'], 2)
        self.assertEqual(response['remaining_count'], 1)
        self.assertEqual(len(response['owed']), 1)

    def test_withdrawn_before_entry_never_consumes_capacity(self):
        # report12 is appended and removed before any edition includes it.  No
        # edition carries its terms, so it is never owed.
        self.call('register-room', {
            'room': 'drums', 'centre': 'hall-west', 'volume': 30, 'max_db': 55, 'wall': 'brick',
        }, role='admin')
        self.call('record-report', {
            'report': 'report12', 'room': 'drums', 'reading': 45, 'inspector': 'Ayla',
            'month': 1, 'remarks': 'loud drum booth',
        })
        self.call('append-change', {
            'change': 'post12', 'report': 'report12', 'revision': 1, 'action': 'upsert',
        })
        self.call('withdraw-report', {'report': 'report12', 'revision': 1}, role='admin')
        self.call('append-change', {
            'change': 'erase12', 'report': 'report12', 'revision': 2, 'action': 'remove',
        })
        response = self.call('repair-backlog', {}, role='viewer')
        self.assertEqual(response['owed'], [])
        built = self.build(through=3)
        self.assertEqual(built['repaired_count'], 0)
        self.assertEqual(built['remaining_count'], 0)

    def test_repeated_word_counts_once_per_report(self):
        self.call('register-room', {
            'room': 'viola', 'centre': 'hall-west', 'volume': 30, 'max_db': 55, 'wall': 'brick',
        }, role='admin')
        self.call('record-report', {
            'report': 'report13', 'room': 'viola', 'reading': 45, 'inspector': 'Ayla',
            'month': 1, 'remarks': 'echo echo echo',
        })
        self.call('append-change', {
            'change': 'post13', 'report': 'report13', 'revision': 1, 'action': 'upsert',
        })
        response = self.build(through=2)
        self.assertEqual(response['repaired_added_terms'], 1)

    def test_retry_same_key_does_not_spend_another_shift(self):
        self.prepare()
        first = self.call('build-supplement', {
            'generation': 'supplement', 'parent': 'base', 'through': 3,
        }, role='admin', key='retry')
        second = self.call('build-supplement', {
            'generation': 'supplement', 'parent': 'base', 'through': 3,
        }, role='admin', key='retry')
        self.assertEqual(first, second)
        self.assertEqual(second['repaired_count'], 2)

    def test_retry_without_key_returns_the_same_plan(self):
        self.prepare()
        first = self.build()
        second = self.build()
        self.assertEqual(first, second)

    def test_conflicting_rebuild_is_rejected(self):
        self.prepare()
        self.build()
        self.rejected(409, 'build-supplement', {
            'generation': 'supplement', 'parent': 'base', 'through': 2,
        }, role='admin', code='generation_exists')

    def test_late_removal_belongs_to_next_shift(self):
        # A hand-off edition carrying two old reports.  Afterwards both are
        # withdrawn (4 and 5 obsolete terms) and two valid reports (3 and 6 new
        # terms) are recorded.  One shift of three repairs the two removals and
        # the six-term report, leaving the three-term report owed.
        for room, report, month, remarks in (
            ('room-a', 'legacy4', 1, 'a1 a2 a3 a4'),
            ('room-b', 'legacy5', 2, 'b1 b2 b3 b4 b5'),
        ):
            self.call('register-room', {
                'room': room, 'centre': 'hall-west', 'volume': 30, 'max_db': 55, 'wall': 'brick',
            }, role='admin')
            self.call('record-report', {
                'report': report, 'room': room, 'reading': 45, 'inspector': 'Ayla',
                'month': month, 'remarks': remarks,
            })
            self.call('append-change', {
                'change': f'post-{report}', 'report': report, 'revision': 1, 'action': 'upsert',
            })
        self.call('build-generation', {
            'generation': 'handoff', 'parent': 'root', 'through': 3,
        }, role='admin')

        for room, report, month, remarks in (
            ('room-c', 'new3', 3, 'one two three'),
            ('room-d', 'new6', 4, 'a b c d e f'),
        ):
            self.call('register-room', {
                'room': room, 'centre': 'hall-west', 'volume': 30, 'max_db': 55, 'wall': 'brick',
            }, role='admin')
            self.call('record-report', {
                'report': report, 'room': room, 'reading': 45, 'inspector': 'Ayla',
                'month': month, 'remarks': remarks,
            })
            self.call('append-change', {
                'change': f'post-{report}', 'report': report, 'revision': 1, 'action': 'upsert',
            })
        for report in ('legacy4', 'legacy5'):
            self.call('withdraw-report', {'report': report, 'revision': 1}, role='admin')
            self.call('append-change', {
                'change': f'erase-{report}', 'report': report, 'revision': 2, 'action': 'remove',
            })

        built = self.call('build-supplement', {
            'generation': 'supplement', 'parent': 'handoff', 'through': 7,
        }, role='admin')
        self.assertEqual([item['report'] for item in built['repaired']],
                         ['legacy5', 'legacy4', 'new6'])
        self.assertEqual(built['remaining'][0]['report'], 'new3')
        self.assertEqual(built['repaired_obsolete_terms'], 9)
        self.assertEqual(built['repaired_added_terms'], 6)

        # The late removal for the three-term report arrives after hand-off.
        self.call('withdraw-report', {'report': 'new3', 'revision': 1}, role='admin')
        self.call('append-change', {
            'change': 'late-remove', 'report': 'new3', 'revision': 2, 'action': 'remove',
        })

        # The next shift sees no work because the late withdrawal cleared it.
        self.assertEqual(self.call('repair-backlog', {'generation': 'supplement'},
                                   role='viewer')['owed'], [])
        # The previous hand-off still verifies what it repaired and left behind.
        record = self.call('supplement-record', {'generation': 'supplement'}, role='viewer')
        self.assertEqual([item['report'] for item in record['repaired']],
                         ['legacy5', 'legacy4', 'new6'])
        self.assertEqual(record['remaining_count'], 1)
        self.assertEqual(record['remaining'][0]['report'], 'new3')

    def test_unknown_supplement_is_missing(self):
        self.rejected(404, 'supplement-record', {'generation': 'absent'}, role='viewer',
                      code='missing_record')

    def test_viewer_cannot_build_supplement(self):
        self.rejected(403, 'build-supplement', {
            'generation': 'supplement', 'parent': 'base', 'through': 1,
        }, role='viewer', code='forbidden')


class BacklogLatencyTests(ScenarioCase):
    """The owed-report query must stay fast while a shift is being worked."""

    def populate(self):
        from runtime import storage
        with storage.transaction(self.db) as conn:
            conn.execute("INSERT INTO rooms VALUES ('r0','c0',1,52,'w',1,'open')")
            for month, report, terms in (
                (1, 'legacy4', ['a1', 'a2', 'a3', 'a4']),
                (2, 'legacy5', ['b1', 'b2', 'b3', 'b4', 'b5']),
            ):
                conn.execute(
                    "INSERT INTO reports VALUES (?, 'r0', 40, 'A', ?, 'seed', 1, 1, 'released')",
                    (report, month),
                )
                for term in terms:
                    conn.execute("INSERT INTO postings VALUES ('base', ?, ?, 1)", (term, report))
            sequence = 1  # the fixture already holds change ``event1`` at 1
            for index in range(1200):
                report = f'ghost{index:04d}'
                room = f'g{index:04d}'
                conn.execute("INSERT INTO rooms VALUES (?, 'gc', 1, 52, 'w', 1, 'open')", (room,))
                conn.execute(
                    "INSERT INTO reports VALUES (?, ?, 40, 'A', 1, 'ghost', 2, 1, 'withdrawn')",
                    (report, room),
                )
                sequence += 1
                conn.execute("INSERT INTO changes VALUES (?, ?, 1, 'upsert', ?)",
                             (f'u{index}', report, sequence))
                sequence += 1
                conn.execute("INSERT INTO changes VALUES (?, ?, 2, 'remove', ?)",
                             (f'r{index}', report, sequence))
        return sequence

    def test_backlog_returns_owed_reports_within_budget(self):
        import statistics
        import time
        self.populate()
        invocation = ('repair-backlog', {}, 'viewer')
        for _ in range(10):
            self.call(*invocation)
        timings = []
        for _ in range(200):
            start = time.perf_counter()
            response = self.call(*invocation)
            timings.append((time.perf_counter() - start) * 1000)
        timings.sort()
        self.assertEqual(response['owed_count'], response['pending'])
        self.assertLessEqual(statistics.quantiles(timings, n=20)[18], 8.0)
