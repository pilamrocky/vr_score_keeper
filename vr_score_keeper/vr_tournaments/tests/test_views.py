from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import Group, User
from ..models import Tournament, Player, Match, Score


class ViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            "user", "user@test.com", "password"
        )
        self.superuser = User.objects.create_superuser(
            "superuser", "superuser@test.com", "password"
        )
        self.tournament = Tournament.objects.create(name="Test Tournament")
        self.player = Player.objects.create(name="Test Player")

    def test_index_view(self):
        self.client.login(username="user", password="password")
        response = self.client.get(reverse("index"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "index.html")

    def test_players_view_as_superuser(self):
        self.client.login(username="superuser", password="password")
        response = self.client.get(reverse("players"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "players.html")

    def test_players_view_as_normal_user(self):
        self.client.login(username="user", password="password")
        response = self.client.get(reverse("players"))
        self.assertEqual(response.status_code, 302)  # Redirects

    def test_tournaments_view(self):
        self.client.login(username="user", password="password")
        response = self.client.get(reverse("tournaments"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "tournaments.html")

    def test_tournament_detail_view_as_superuser(self):
        self.client.login(username="superuser", password="password")
        response = self.client.get(
            reverse("tournament_detail", args=[self.tournament.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "tournament_detail.html")

    def test_create_tournament_view_as_superuser(self):
        self.client.login(username="superuser", password="password")
        response = self.client.post(
            reverse("create_tournament"),
            {"name": "New Tournament", "date": "2024-01-01", "points_to_win": 40},
        )
        self.assertEqual(response.status_code, 302)  # Redirects after creation
        self.assertTrue(Tournament.objects.filter(name="New Tournament").exists())

    def test_tournament_detail_renders_zero_scores(self):
        self.client.login(username="superuser", password="password")
        player_with_score = Player.objects.create(name="Player With Score")
        player_with_zero = Player.objects.create(name="Player With Zero")
        self.tournament.players.add(player_with_score, player_with_zero)
        match = Match.objects.create(tournament=self.tournament)
        Score.objects.create(player=player_with_score, match=match, score=2)
        Score.objects.create(player=player_with_zero, match=match, score=0)

        response = self.client.get(
            reverse("tournament_detail", args=[self.tournament.pk])
        )

        self.assertContains(response, '<td class="has-text-centered">0</td>')


class TournamentCompletionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("scorekeeper")
        self.user.groups.add(Group.objects.create(name="powerUser"))
        self.client.force_login(self.user)
        self.tournament = Tournament.objects.create(name="Final", points_to_win=30)
        self.players = [Player.objects.create(name=f"Player {i}") for i in range(4)]
        self.tournament.players.add(*self.players)
        for points in [4] * 6 + [2]:
            match = Match.objects.create(tournament=self.tournament)
            Score.objects.create(match=match, player=self.players[0], score=points)
        self.detail_url = reverse("tournament_detail", args=[self.tournament.pk])
        self.add_url = reverse("create_match", args=[self.tournament.pk])
        self.recheck_url = reverse("recheck_winner", args=[self.tournament.pk])

    def submit_match(self, ranks):
        response = self.client.post(
            self.add_url,
            {"tournament": self.tournament.pk, "date": "2026-12-22"},
        )
        match = self.tournament.matches.latest("pk")
        self.assertRedirects(
            response, reverse("create_score", args=[match.pk]),
            fetch_redirect_response=False,
        )
        response = self.client.post(
            reverse("create_score", args=[match.pk]),
            {f"rank_{player.pk}": rank for player, rank in zip(self.players, ranks)},
        )
        self.assertRedirects(response, reverse("index"), fetch_redirect_response=False)
        return match

    def test_delete_winning_match_reopens_and_allows_replacement(self):
        wrong_match = self.submit_match([1, 2, 3, 4])
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, self.players[0].name)
        dashboard = self.client.get(reverse("index"))
        self.assertEqual(dashboard.context["active_tournaments"], [])
        self.assertContains(dashboard, self.detail_url)
        self.assertNotContains(dashboard, self.add_url)

        response = self.client.post(reverse("delete_match", args=[wrong_match.pk]))
        self.assertRedirects(response, self.detail_url)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, "")
        self.assertContains(self.client.get(self.detail_url), self.add_url)
        self.assertContains(self.client.get(reverse("index")), self.add_url)

        self.submit_match([2, 1, 3, 4])
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, "")
        self.submit_match([1, 2, 3, 4])
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, self.players[0].name)

    def test_delete_match_keeps_tournament_closed_if_winner_still_qualifies(self):
        self.submit_match([1, 2, 3, 4])
        extra_match = self.submit_match([1, 2, 3, 4])
        self.client.post(reverse("delete_match", args=[extra_match.pk]))
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, self.players[0].name)

    def test_correcting_saved_scores_reopens_tournament(self):
        match = self.submit_match([1, 2, 3, 4])
        response = self.client.post(
            reverse("create_score", args=[match.pk]),
            {f"rank_{player.pk}": rank for player, rank in zip(self.players, [2, 1, 3, 4])},
        )
        self.assertRedirects(response, reverse("index"), fetch_redirect_response=False)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, "")
        self.assertEqual(match.scores.count(), 4)

    def test_recheck_repairs_existing_stale_winner(self):
        self.tournament.winner = self.players[0].name
        self.tournament.save(update_fields=["winner"])
        self.assertContains(self.client.get(self.detail_url), self.recheck_url)
        self.assertEqual(self.client.get(self.recheck_url).status_code, 405)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, self.players[0].name)
        self.assertRedirects(self.client.post(self.recheck_url), self.detail_url)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, "")

    def test_normal_user_cannot_recheck_winner(self):
        self.tournament.winner = self.players[0].name
        self.tournament.save(update_fields=["winner"])
        self.client.force_login(User.objects.create_user("viewer"))
        response = self.client.post(self.recheck_url)
        self.assertEqual(response.status_code, 302)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.winner, self.players[0].name)
