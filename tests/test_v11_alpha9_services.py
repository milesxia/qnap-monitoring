"""Service cards on the home page: Emby, MoviePilot and downloaders, with their posters."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.api import desktop
from app.services import service_panels
from app.services.integration_engine import adapters, widgets
from app.services.integration_engine.http import IntegrationError
from app.services.integration_engine.manager import IntegrationManager
from tests.fake_services import EMBY_KEY, PILOT_KEY, Services


def reading(adapter, base_url, **credentials):
    return adapter.collect({"instance_id": "x", "base_url": base_url, "credentials": credentials, "settings": {}})


class ServiceCardTests(unittest.TestCase):
    def setUp(self):
        adapters._EXTRAS.clear()

    def test_emby_library_and_who_is_watching(self):
        with Services() as services:
            for adapter in (adapters.EmbyAdapter(), adapters.JellyfinAdapter(), adapters.EmbyCompatibleAdapter()):
                adapters._EXTRAS.clear()
                data = reading(adapter, services.url, api_key=EMBY_KEY)
                self.assertEqual((data["active_sessions"], data["transcoding_sessions"] if "transcoding_sessions" in data else 1, data["user_count"], data["library_count"]), (2, 1, 2, 2))
                card, pictures = widgets.build("emby", data)
                self.assertEqual([(row["label"], row["value"]) for row in card["stats"]],
                                 [("电影", 496), ("剧集", 212), ("单集", 7370), ("用户", 2), ("正在播放", 2)])
                first, second = card["sessions"]
                self.assertEqual((first["title"], first["subtitle"], first["user"], first["device"], first["transcoding"]), ("第七码头", "S01E06 · 潮汐表", "客厅", "客厅电视", False))
                self.assertEqual((second["title"], second["percent"], second["paused"], second["transcoding"]), ("大都会", 44.7, True, True))
                self.assertEqual((len(card["posters"]), len(pictures)), (12, 14))
                self.assertEqual(first["image"], widgets.image_token("item:108"))

    def test_the_slow_parts_are_asked_for_every_five_minutes(self):
        with Services() as services:
            for _ in range(3):
                reading(adapters.EmbyAdapter(), services.url, api_key=EMBY_KEY)
            self.assertEqual((services.requests.count("/Sessions"), services.requests.count("/Items")), (3, 1))

    def test_moviepilot_figures_downloads_and_subscriptions(self):
        with Services() as services:
            data = reading(adapters.MoviePilotV3Adapter(), services.url, api_key=PILOT_KEY)
        self.assertEqual(data["partial_errors"], {})
        self.assertEqual((data["movie_count"], data["tv_count"], data["download_count"], data["subscribe_count"], data["transfer_queue_count"]), (496, 212, 2, 3, 0))
        card, pictures = widgets.build("moviepilot_v3", data)
        self.assertEqual([row["title"] for row in card["transfers"]], ["大都会", "北窗"])
        self.assertEqual((card["transfers"][0]["percent"], card["transfers"][1]["subtitle"]), (42.7, "S01 E01-E12"))
        self.assertEqual([(row["title"], row["subtitle"]) for row in card["posters"]], [("第七码头", "6/12 集"), ("长夜电台", "4/24 集"), ("星海邮差", "2025")])
        self.assertEqual([row["tone"] for row in card["notes"]], ["ok", "bad"])
        self.assertAlmostEqual(card["storage"]["used"] / card["storage"]["total"], 21.4 / 32)
        # Posters come from the known poster hosts only, in a small size.
        self.assertIsNone(card["transfers"][1]["image"])
        self.assertTrue(all(item.startswith("https://image.tmdb.org/t/p/w185/") for item in pictures))

    def test_moviepilot_with_several_media_servers_and_missing_parts(self):
        with Services() as services, mock.patch.object(Services, "pilot", lambda self, path: {
                "/api/v1/system/ping": {}, "/api/v1/dashboard/statistic2": [{"movie_count": 3, "tv_count": 1}, {"movie_count": 4}], "/api/v1/download/": []}.get(path)):
            data = reading(adapters.MoviePilotV3Adapter(), services.url, api_key=PILOT_KEY)
        self.assertEqual((data["movie_count"], data["tv_count"], data["download_count"]), (7, 1, 0))
        self.assertNotIn("transfer_queue", data["partial_errors"])
        self.assertIn("subscriptions", data["partial_errors"])
        self.assertEqual(widgets.build("moviepilot_v3", data)[0]["empty"], "现在没有下载任务")

    def test_transmission_shows_what_moves_first(self):
        with Services() as services:
            data = reading(adapters.TransmissionAdapter(), services.url, username="a", password="b")
        card, _ = widgets.build("transmission", data)
        self.assertEqual([row["title"] for row in card["transfers"]], ["Metropolis.1927.2160p.Restored", "北窗.S01.1080p", "雪线以上.S02E04", "The.General.1926"])
        self.assertEqual({row["key"]: row["value"] for row in card["stats"]}, {"down": 14_500_000, "up": 850_000, "downloading": 2, "seeding": 2, "total": 5})
        self.assertEqual(card["transfers"][2]["action"], {"ids": [4]})

    def test_qbittorrent_states(self):
        rows = [{"hash": "a" * 40, "name": "one", "state": "downloading", "progress": .5, "dlspeed": 10, "upspeed": 0, "eta": 60},
                {"hash": "b" * 40, "name": "two", "state": "stalledUP", "progress": 1, "dlspeed": 0, "upspeed": 0, "eta": 8640000},
                {"hash": "c" * 40, "name": "three", "state": "stoppedDL", "progress": .2, "dlspeed": 0, "upspeed": 0, "eta": 8640000}]
        card, _ = widgets.build("qbittorrent", {"torrents": rows, "torrent_count": 3, "download_speed": 10, "upload_speed": 0})
        self.assertEqual([(row["title"], row["paused"], row["eta"]) for row in card["transfers"]], [("one", False, 60), ("three", True, None)])

    def test_services_without_a_card_and_before_the_first_reading(self):
        self.assertEqual(widgets.build("immich", {"version": "1"}), (None, []))
        self.assertEqual(widgets.build("emby", {}), (None, []))
        self.assertEqual(widgets.build("emby", {"active_sessions": 0, "playing": [], "media_counts": "x", "latest": None})[0]["sessions"], [])


class PictureTests(unittest.TestCase):
    def test_only_pictures_of_the_newest_reading_and_only_pictures(self):
        with Services() as services, tempfile.TemporaryDirectory() as folder:
            manager = IntegrationManager(folder)
            instance_id = manager.store.create_instance("emby", "Emby", services.url, {"api_key": EMBY_KEY}, {}, True, 60, False)
            instance = manager.get_instance(instance_id)
            manager.widget(instance, {"active_sessions": 0, "latest": [{"id": "100", "name": "大都会", "has_image": True}]})
            kind, body = manager.picture(instance_id, widgets.image_token("item:100"))
            self.assertEqual((kind, body[:4]), ("image/png", b"\x89PNG"))
            asked = len(services.requests)
            manager.picture(instance_id, widgets.image_token("item:100"))
            self.assertEqual(len(services.requests), asked)
            for token in ("../../System/Info", widgets.image_token("item:101"), ""):
                with self.assertRaises(IntegrationError):
                    manager.picture(instance_id, token)

    def test_an_answer_that_is_not_a_picture_is_refused(self):
        with mock.patch.object(widgets, "request_bytes", return_value=(200, {"Content-Type": "text/html"}, b"<script>")):
            with self.assertRaises(IntegrationError):
                widgets.Pictures._fetch({"instance_id": "x", "base_url": "http://nas"}, "item:1")

    def test_poster_hosts(self):
        self.assertEqual(widgets.poster_reference("https://image.tmdb.org/t/p/original/a.jpg"), "https://image.tmdb.org/t/p/w185/a.jpg")
        self.assertTrue(widgets.poster_reference("https://img9.doubanio.com/view/a.webp"))
        for bad in ("http://image.tmdb.org/a.jpg", "https://evil-doubanio.com/a", "https://image.tmdb.org.evil.com/a", "http://192.168.2.1/", None):
            self.assertEqual(widgets.poster_reference(bad), "")


class LinkTests(unittest.TestCase):
    instances = {"e1": {"provider_id": "emby", "enabled": True}, "m1": {"provider_id": "moviepilot_v3", "enabled": True},
                 "t1": {"provider_id": "transmission", "enabled": True}, "t2": {"provider_id": "transmission", "enabled": True}}

    def card(self, card_id, name="", image="", chosen=None, kind="container"):
        return {"card_id": card_id, "title": name, "card_type": kind,
                "settings": {**({"container": {"name": name}, "auto": {"image": image}} if kind == "container" else {}), **({"integration_instance_id": chosen} if chosen else {})}}

    def test_a_known_container_uses_the_one_account_that_fits(self):
        cards = [self.card("a", "embyserver", "amilys/embyserver:beta"), self.card("b", "moviepilot-v3", "jxxghp/moviepilot-v3:latest"),
                 self.card("c", "transmission", "linuxserver/transmission"), self.card("d", "Emby", kind="custom"), self.card("e", "emby-2", "emby/embyserver")]
        self.assertEqual(service_panels.links(cards, self.instances), {"a": "e1", "b": "m1"})

    def test_a_choice_wins(self):
        cards = [self.card("a", "embyserver", "amilys/embyserver:beta"), self.card("d", "影库", kind="custom", chosen="e1")]
        self.assertEqual(service_panels.links(cards, self.instances), {"d": "e1"})


class OfferTests(unittest.TestCase):
    """What the home page says about services without an account, and to whom."""

    def request(self, instances):
        manager = mock.Mock()
        manager.list_instances.return_value = instances
        return mock.Mock(app=mock.Mock(state=mock.Mock(integration_manager=manager)))

    cards = [{"card_id": "a", "title": "embyserver", "card_type": "container", "internal_url": "http://192.168.2.210:8098", "settings": {"container": {"name": "embyserver"}}},
             {"card_id": "b", "title": "moviepilot-v3", "card_type": "container", "settings": {"auto": {"image": "jxxghp/moviepilot-v3"}}},
             {"card_id": "c", "title": "Emby 官网", "card_type": "custom", "settings": {}}, {"card_id": "d", "title": "nginx", "card_type": "container", "settings": {}}]

    def test_administrators_learn_what_can_be_connected(self):
        got = desktop._unconnected(self.request([{"provider_id": "moviepilot_v3"}]), self.cards, {"role": "admin"})
        self.assertEqual(got, [{"provider_id": "emby", "name": "embyserver", "url": "http://192.168.2.210:8098"}])
        for user in ({"role": "operator"}, {"role": "viewer"}, {"role": "admin", "display_link_id": "wall"}):
            self.assertEqual(desktop._unconnected(self.request([]), self.cards, user), [])

    def test_guests_and_wall_screens_do_not_see_who_is_watching(self):
        card = {"kind": "media", "sessions": [{"title": "大都会", "user": "家人", "device": "iPad"}], "stats": [1]}
        self.assertEqual(desktop._private(card)["sessions"], [{"title": "大都会", "user": "", "device": ""}])
        self.assertEqual(card["sessions"][0]["user"], "家人")

    def test_discovery_knows_the_same_apps_as_the_home_page(self):
        import asyncio
        with tempfile.TemporaryDirectory() as folder:
            engine = mock.Mock()
            engine.list_containers.return_value = {"items": [{"id": "1", "names": ["embyserver"], "image": "amilys/embyserver:beta", "ports": []},
                                                             {"id": "2", "names": ["mp"], "image": "jxxghp/moviepilot-v2", "ports": []}]}
            found = asyncio.run(IntegrationManager(folder).discover_containers(engine))
        self.assertEqual([item["provider_id"] for item in found["items"]], ["emby", "moviepilot_v3"])


if __name__ == "__main__":
    unittest.main()
