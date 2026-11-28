"""Permanent addresses, scoped partitions and atomic catalog corrections."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.db.models import UUIDField, Value
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from app.models import FloppyIdentity, FloppyIdentityDecision, Item, PlaybackProgress
from app.services.floppy_identity import (
    edition_identities,
    identity_for_item,
    identity_group_expression,
    identity_refs,
    member_identities,
    member_item_ids,
    part_identities,
    record_verified_link,
    resolve_identity,
    set_relationship,
    source_identities,
)
from app.services.tv_switch_decision import (
    SwitchDecision,
    record_verified_switch,
    switch_relationships_allowed,
)


def item(media_id, kind="movie", **kwargs):
    return Item.objects.create(
        source="tmdb",
        media_id=media_id,
        media_type=kind,
        title=f"Original {media_id}",
        **kwargs,
    )


class PublishedAddresses(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(username="catalog-direct")
        cls.owner = get_user_model().objects.create_user(
            username="corrects-own-library"
        )
        cls.other = get_user_model().objects.create_user(username="other-library")
        cls.items = [item(str(number)) for number in range(3)]
        cls.a, cls.b, cls.c = [identity_for_item(i) for i in cls.items]
        for movie in cls.items:
            PlaybackProgress.objects.create(
                user=cls.owner, item=movie, position_seconds=80
            )

    def test_permanent_types_original_address_and_tombstone(self):
        catalog = [
            (item("show", "tv", library_media_type="anime"), "show"),
            (item("anime-movie", "anime", format="Movie"), "movie"),
            (item("season", "season", season_number=0), "season"),
            (item("episode", "episode", season_number=0, episode_number=1), "episode"),
        ]
        for physical, kind in catalog:
            typed = identity_for_item(physical)
            self.assertEqual(
                (typed.kind, typed.library_media_type),
                (kind, physical.library_media_type),
            )
            self.assertEqual(resolve_identity(kind, typed.pk), typed)
        self.assertIsNone(identity_for_item(item("book", "book")))
        physical = catalog[0][0]
        address = identity_for_item(physical)
        physical.title = "Updated"
        physical.save(update_fields=["title"])
        physical.delete()
        retired = resolve_identity("show", address.pk)
        self.assertIsNone(retired.item_id)
        self.assertEqual(retired.original_title, "Original show")
        newer = item("show", "tv", library_media_type="anime")
        self.assertNotEqual(identity_for_item(newer).pk, retired.pk)
        self.assertEqual(
            list(source_identities("tmdb", "tv", "show")),
            [retired, identity_for_item(newer)],
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            FloppyIdentity.objects.filter(pk=retired.pk).update(item_id=newer.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FloppyIdentity.objects.filter(pk=retired.pk).update(source="other")
        with self.assertRaises(FloppyIdentity.DoesNotExist):
            resolve_identity("movie", retired.pk)
        addressed = (
            Item.objects.filter(pk=newer.pk)
            .annotate(
                original=Value(retired.pk, output_field=UUIDField()),
                key=identity_group_expression(None, identity_field="original"),
            )
            .values_list("key", flat=True)
            .get()
        )
        self.assertEqual(addressed, f"floppy:{retired.pk.hex}")

    def test_unknown_anime_waits_for_format_and_reissues_existing_state_once(self):
        for mode, kind, fmt in [("save", "movie", "Movie"), ("bulk", "show", "OVA")]:
            anime = item(f"unknown-{mode}", "anime", format="Unknown")
            self.assertIsNone(identity_for_item(anime))
            anime.format = fmt
            with patch("app.services.sync_lock.publish_relationship_change") as publish:
                if mode == "save":
                    anime.save(update_fields=["format"])
                else:
                    Item.objects.bulk_update([anime], ["format"])
                address = identity_for_item(anime)
                self.assertEqual(address.kind, kind)
                Item.objects.filter(pk=anime.pk).update(format="Movie")
                self.assertEqual(resolve_identity(kind, address.pk).pk, address.pk)
                publish.assert_called_once_with(None, [anime.pk])

    def test_bulk_creation_registers_the_same_typed_addresses_as_a_direct_insert(self):
        direct = item("direct", "tv")
        batch = Item.objects.bulk_create(
            [
                Item(source="tvdb", media_id="bulk", media_type="tv", title="Series"),
                Item(
                    source="tvdb",
                    media_id="bulk",
                    media_type="season",
                    title="Specials",
                    season_number=0,
                ),
            ]
        )
        addresses = [identity_for_item(record) for record in [direct, *batch]]
        self.assertEqual([row.kind for row in addresses], ["show", "show", "season"])
        self.assertEqual(len({row.pk for row in addresses}), 3)

    def test_private_sources_allow_independent_personal_corrections_only(self):
        private = Item.objects.create(
            source="manual", media_id="owned", media_type="movie", title="Private movie"
        )
        anchor = identity_for_item(private)
        PlaybackProgress.objects.create(
            user=self.owner, item=private, position_seconds=40
        )
        with self.assertRaises(PermissionDenied):
            set_relationship(self.admin, self.a, anchor, "link", shared=True)
        self.assertTrue(set_relationship(self.owner, self.a, anchor, "link"))
        self.assertCountEqual(member_identities(self.a, self.owner), [self.a, anchor])
        self.assertCountEqual(member_identities(self.a, self.other), [self.a])

    def test_visible_roots_match_scoped_sql_grouping_and_original_uuids(self):
        with self.assertRaises(PermissionDenied):
            set_relationship(self.owner, self.a, self.b, "link", shared=True)
        with self.assertRaises(PermissionDenied):
            set_relationship(self.other, self.a, self.b, "link")
        self.assertTrue(
            set_relationship(self.admin, self.a, self.b, "link", shared=True)
        )
        self.assertFalse(
            set_relationship(self.admin, self.b, self.a, "link", shared=True)
        )
        self.assertTrue(set_relationship(self.owner, self.b, self.c, "link"))
        self.assertCountEqual(
            member_item_ids(self.a, self.owner), [i.pk for i in self.items]
        )
        self.assertCountEqual(
            member_item_ids(self.a, self.other), [i.pk for i in self.items[:2]]
        )
        self.assertCountEqual(
            member_item_ids(self.a, None), [i.pk for i in self.items[:2]]
        )
        refs = identity_refs(self.items, self.owner.pk)
        self.assertEqual({r["group_id"] for r in refs.values()}, {str(self.a.pk)})
        self.assertEqual(len({r["floppy_id"] for r in refs.values()}), 3)
        book = item("a", "book")
        keys = dict(
            Item.objects.filter(pk__in=[i.pk for i in [*self.items, book]])
            .annotate(group_key=identity_group_expression(self.owner))
            .values_list("pk", "group_key")
        )
        self.assertEqual({keys[i.pk] for i in self.items}, {f"floppy:{self.a.pk.hex}"})
        self.assertEqual(keys[book.pk], f"item:{book.pk}")
        self.assertEqual(FloppyIdentityDecision.objects.count(), 2)

    def test_explicit_unlink_blocks_indirect_edges_but_authorized_pair_can_reverse_it(
        self,
    ):
        set_relationship(self.admin, self.a, self.b, "link", shared=True)
        set_relationship(self.admin, self.b, self.c, "link", shared=True)
        set_relationship(self.admin, self.a, self.b, "unlink", shared=True)
        for actor, shared in [(self.admin, True), (self.owner, False)]:
            with self.assertRaisesMessage(ValidationError, "explicitly separated"):
                set_relationship(actor, self.a, self.c, "link", shared=shared)
        with self.assertRaisesMessage(ValidationError, "explicitly separated"):
            set_relationship(self.owner, self.a, self.b, "link")
        self.assertCountEqual(member_identities(self.a, None), [self.a])
        self.assertCountEqual(member_identities(self.b, None), [self.b, self.c])
        set_relationship(self.admin, self.a, self.b, "link", shared=True)
        set_relationship(self.owner, self.a, self.b, "unlink")
        self.assertNotIn(self.b, member_identities(self.a, self.owner))
        self.assertIn(self.b, member_identities(self.a, self.other))
        self.assertEqual(
            FloppyIdentityDecision.objects.filter(current=False).count(), 2
        )

    def test_editions_and_parts_have_no_title_or_watch_effect(self):
        set_relationship(self.admin, self.a, self.b, "link_edition", shared=True)
        set_relationship(self.admin, self.a, self.c, "add_part", shared=True)
        self.assertCountEqual(edition_identities(self.a, self.owner), [self.a, self.b])
        self.assertCountEqual(part_identities(self.a, self.owner), [self.c])
        self.assertCountEqual(member_identities(self.a, self.owner), [self.a])
        with self.assertRaises(ValidationError):
            set_relationship(self.admin, self.c, self.a, "add_part", shared=True)
        with self.assertRaises(ValidationError):
            set_relationship(
                self.admin,
                self.a,
                identity_for_item(item("tv", "tv")),
                "link",
                shared=True,
            )

    def test_callback_failure_rolls_audit_and_projection_back(self):
        with patch(
            "app.services.sync_lock.publish_relationship_change",
            side_effect=RuntimeError("rollback"),
        ):
            with self.assertRaises(RuntimeError):
                set_relationship(self.admin, self.a, self.b, "link", shared=True)
        self.assertFalse(FloppyIdentityDecision.objects.exists())
        self.assertCountEqual(member_identities(self.a, self.admin), [self.a])
        self.assertTrue(
            set_relationship(self.admin, self.a, self.b, "link", shared=True)
        )

    def test_private_part_does_not_veto_a_later_shared_decision(self):
        set_relationship(self.owner, self.b, self.a, "add_part")
        self.assertCountEqual(part_identities(self.b, self.owner), [self.a])
        self.assertTrue(
            set_relationship(self.admin, self.a, self.b, "add_part", shared=True)
        )
        for viewer in (self.owner, self.other):
            self.assertCountEqual(part_identities(self.a, viewer), [self.b])
            self.assertFalse(part_identities(self.b, viewer).exists())

    def test_editions_follow_title_aliases_but_only_explicit_same_editions_collapse(
        self,
    ):
        set_relationship(self.admin, self.a, self.b, "link", shared=True)
        self.assertCountEqual(edition_identities(self.a, self.owner), [self.a])
        set_relationship(self.admin, self.b, self.c, "link_edition", shared=True)
        for anchor in (self.a, self.b):
            self.assertCountEqual(
                edition_identities(anchor, self.owner), [self.a, self.b, self.c]
            )
        set_relationship(self.admin, self.a, self.b, "same_edition", shared=True)
        with self.assertRaisesMessage(ValidationError, "alternate edition"):
            set_relationship(self.admin, self.a, self.b, "link_edition", shared=True)
        for anchor in (self.a, self.b):
            self.assertCountEqual(
                edition_identities(anchor, self.owner), [self.a, self.c]
            )
        set_relationship(self.owner, self.a, self.c, "unlink")
        self.assertCountEqual(edition_identities(self.b, self.owner), [self.a])

    def test_catalog_merge_detaches_the_original_address(self):
        from app.services.item_merge import merge_item
        from app.services.metadata_resolution import _merge_stray_season_item

        source, target = item("merge-a"), item("merge-b")
        address = identity_for_item(source)
        merge_item(source, target)
        self.assertIsNone(resolve_identity("movie", address.pk).item_id)
        self.assertEqual(identity_for_item(target).item_id, target.pk)
        first = item("seasons", "season", season_number=0)
        stray = item("seasons", "season", season_number=0, library_media_type="tv")
        address = identity_for_item(stray)
        _merge_stray_season_item(first, stray)
        self.assertIsNone(resolve_identity("season", address.pk).item_id)

    def test_replayed_official_series_link_cannot_cross_an_explicit_negative(self):
        a, b = (
            identity_for_item(item("101", "tv")),
            identity_for_item(
                Item.objects.create(
                    source="tvdb", media_type="tv", media_id="501", title="Peer"
                )
            ),
        )
        with (
            patch("app.providers.tmdb.verified_tvdb_series_id", return_value="501"),
            patch("app.providers.tvdb.series_accepts_tmdb_id", return_value=True),
        ):
            separate = identity_for_item(item("101", "tv", library_media_type="anime"))
            self.assertFalse(record_verified_link(separate, b))
            self.assertTrue(record_verified_link(a, b))
            decision = FloppyIdentityDecision.objects.get(
                left_id__in=[a.pk, b.pk], right_id__in=[a.pk, b.pk]
            )
            self.assertEqual(
                decision.evidence["series"], {"tmdb": "101", "tvdb": "501"}
            )
            set_relationship(self.admin, a, b, "unlink", shared=True)
            self.assertFalse(record_verified_link(a, b))
            self.assertCountEqual(member_identities(a, None), [a])

    def test_verified_switch_preflight_and_apply_share_scoped_separation(self):
        from app.models import TV, Status

        a = item("101", "tv")
        b = Item.objects.create(
            source="tvdb", media_id="501", media_type="tv", title="Peer"
        )
        left, right = identity_for_item(a), identity_for_item(b)
        decision = SwitchDecision(
            a.pk, "tmdb", "101", "tvdb", "501", self.owner.pk, revision="checked"
        )
        for physical in (a, b):
            TV.objects.create(
                user=self.owner, item=physical, status=Status.PLANNING.value
            )
        self.assertTrue(switch_relationships_allowed(decision))
        self.assertTrue(record_verified_switch(decision, [(a, b)]))
        self.assertTrue(record_verified_switch(decision, [(a, b)]))
        self.assertEqual(
            FloppyIdentityDecision.objects.filter(origin="provider").count(), 1
        )
        self.assertCountEqual(member_identities(left, self.other), [left])
        set_relationship(self.owner, left, right, "unlink")
        self.assertFalse(switch_relationships_allowed(decision))
        self.assertFalse(record_verified_switch(decision, [(a, b)]))
        self.assertCountEqual(member_identities(left, self.owner), [left])

    def test_verified_switch_locks_endpoints_once_and_checks_later_pairs(self):
        source = item("101", "tv")
        target = Item.objects.create(
            source="tvdb", media_id="501", media_type="tv", title="Peer"
        )
        first = item("101", "season", season_number=1)
        second = item("101", "season", season_number=2)
        destination = Item.objects.create(
            source="tvdb",
            media_id="501",
            media_type="season",
            season_number=1,
            title="Peer season",
        )
        set_relationship(
            self.admin,
            identity_for_item(first),
            identity_for_item(second),
            "unlink",
            shared=True,
        )
        decision = SwitchDecision(
            source.pk,
            source.source,
            source.media_id,
            target.source,
            target.media_id,
            None,
            revision="checked",
            target_seasons={1: 1, 2: 1},
        )

        with CaptureQueriesContext(connection) as queries:
            self.assertFalse(
                record_verified_switch(
                    decision,
                    [(source, target), (first, destination), (second, destination)],
                )
            )

        endpoint_reads = [
            query["sql"]
            for query in queries
            if query["sql"].startswith('SELECT "app_floppyidentity".')
            and '"app_floppyidentity"."has_relationships"' in query["sql"]
        ]
        self.assertEqual(len(endpoint_reads), 1)
        if connection.features.has_select_for_update:
            self.assertIn("FOR UPDATE", endpoint_reads[0])
        self.assertFalse(
            FloppyIdentityDecision.objects.filter(origin="provider").exists()
        )
        self.assertFalse(identity_for_item(destination).has_relationships)

    def test_published_address_cannot_be_discarded_by_an_orm_cleanup(self):
        from django.db.models.deletion import ProtectedError

        with self.assertRaises(ProtectedError):
            self.a.delete()
        with self.assertRaises(ProtectedError):
            FloppyIdentity.objects.filter(pk=self.a.pk).delete()
        self.assertEqual(resolve_identity("movie", self.a.pk).item_id, self.items[0].pk)


class ConcurrentLinks(TransactionTestCase):
    def test_two_writers_do_not_duplicate_an_edge_or_restore_an_indirect_link(self):
        admin = get_user_model().objects.create_superuser(username="concurrent-catalog")
        a, b, c = [identity_for_item(item(str(n))) for n in range(3)]
        set_relationship(admin, a, c, "unlink", shared=True)
        start = Barrier(2)

        def link_pair(left, right):
            try:
                start.wait(12)
                try:
                    return set_relationship(admin, left, right, "link", shared=True)
                except ValidationError:
                    return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            actions = [
                workers.submit(link_pair, left, right)
                for left, right in [(a, b), (b, c)]
            ]
            self.assertCountEqual(
                [task.result(timeout=15) for task in actions], [True, False]
            )
        self.assertNotIn(c, member_identities(a, None))
        self.assertEqual(
            FloppyIdentityDecision.objects.filter(current=True, linked=True).count(), 1
        )
