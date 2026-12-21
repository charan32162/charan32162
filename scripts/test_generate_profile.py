from __future__ import annotations

import io
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate_profile as profile


class ContributionStreakTests(unittest.TestCase):
    def test_counts_current_and_longest_streak_with_yesterday_as_last_active_day(self) -> None:
        days = [
            {"date": "2026-12-16", "count": 1},
            {"date": "2026-12-17", "count": 2},
            {"date": "2026-12-18", "count": 1},
            {"date": "2026-12-20", "count": 1},
        ]

        current, longest = profile.calculate_streaks(days, date(2026, 12, 21))

        self.assertEqual((current, longest), (1, 3))

    def test_no_recent_contribution_has_zero_current_streak(self) -> None:
        days = [
            {"date": "2026-12-17", "count": 1},
            {"date": "2026-12-18", "count": 1},
        ]

        self.assertEqual(profile.calculate_streaks(days, date(2026, 12, 21)), (0, 2))

    def test_today_contribution_extends_current_streak(self) -> None:
        days = [
            {"date": "2026-12-20", "count": 1},
            {"date": "2026-12-21", "count": 1},
        ]

        self.assertEqual(profile.calculate_streaks(days, date(2026, 12, 21)), (2, 2))


class ActivitySummaryTests(unittest.TestCase):
    def test_groups_same_day_events_and_ignores_events_outside_the_window(self) -> None:
        events = [
            {"type": "PushEvent", "created_at": "2026-12-21T08:00:00Z", "repo": {"name": "charan32162/TasteAI"}},
            {"type": "PushEvent", "created_at": "2026-12-21T07:00:00Z", "repo": {"name": "charan32162/TasteAI"}},
            {"type": "CreateEvent", "created_at": "2026-12-01T07:00:00Z", "repo": {"name": "charan32162/RootLens"}},
        ]

        result = profile.summarize_activity(events, date(2026, 12, 8))

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["type"], "PushEvent")
        self.assertEqual(result[0]["count"], 2)


class SvgGenerationTests(unittest.TestCase):
    def test_banner_uses_a_high_resolution_vector_avatar_without_external_image_requests(self) -> None:
        profile_config = profile.load_config(
            Path(__file__).resolve().parents[1] / "config" / "profile.json"
        )
        avatar = Image.new("RGB", (16, 16))
        for y in range(16):
            for x in range(16):
                avatar.putpixel((x, y), (15, 170, 210) if x < 8 else (12, 24, 40))
        encoded_avatar = io.BytesIO()
        avatar.save(encoded_avatar, format="PNG")

        document = profile.make_banner(profile_config, encoded_avatar.getvalue())
        root = ET.fromstring(document)
        vector = root.find(".//*[@id='avatar-vector']")

        self.assertIsNotNone(vector)
        self.assertEqual(vector.get("data-resolution"), "512")
        self.assertEqual(vector.get("data-colors"), "128")
        self.assertGreater(len(vector.findall("{http://www.w3.org/2000/svg}path")), 1)
        fills = {path.get("fill") for path in vector.findall("{http://www.w3.org/2000/svg}path")}
        self.assertIn("#0faad2", fills)
        self.assertIn("#0c1828", fills)
        self.assertEqual(root.findall(".//{http://www.w3.org/2000/svg}image"), [])
        self.assertNotIn("data:image/", document)
        self.assertNotIn("avatars.githubusercontent.com", document)

    def test_saved_avatar_preserves_the_portrait_without_account_avatar(self) -> None:
        profile_config = profile.load_config(
            Path(__file__).resolve().parents[1] / "config" / "profile.json"
        )
        avatar = Image.new("RGB", (16, 16), (50, 80, 120))
        encoded = io.BytesIO()
        avatar.save(encoded, format="PNG")
        original = profile.make_banner(profile_config, encoded.getvalue())
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "portrait.svg"
            source.write_text(original, encoding="utf-8")
            saved = profile.load_saved_avatar(source)
            regenerated = profile.make_banner(profile_config, saved_avatar=saved)
            self.assertEqual(original, regenerated)

    def test_generated_banner_retains_the_configured_saved_portrait(self) -> None:
        root = Path(__file__).resolve().parents[1]
        profile_config = profile.load_config(root / "config" / "profile.json")
        saved_path = root / "config" / profile_config["saved_banner_avatar"]
        generated_banner = (root / "assets" / "banner.svg").read_text(encoding="utf-8")

        self.assertEqual(
            profile.load_saved_avatar(saved_path),
            profile.load_saved_avatar(root / "assets" / "banner.svg"),
        )
        self.assertNotIn("avatars.githubusercontent.com", generated_banner)

    def test_generated_svg_is_well_formed_and_reduced_motion_is_supported(self) -> None:
        document = profile.make_contributions(
            {
                "window_start": "2026-12-01",
                "today": "2026-12-21",
                "contributions": {
                    "total": 1,
                    "current_streak": 1,
                    "longest_streak": 1,
                    "days": [{"date": "2026-12-21", "count": 1}],
                },
            }
        )
        root = ET.fromstring(document)

        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertIn("prefers-reduced-motion: reduce", document)
        self.assertIn("2026-12-21: 1 contributions", document)

    def test_project_cards_escape_dynamic_content(self) -> None:
        project = {
            "name": "Example <Project>",
            "eyebrow": "SAFE & VERIFIED",
            "description": "A & B",
            "features": ["<script> is plain text", "Feature two", "Feature three"],
            "architecture": "Python",
            "evidence": "Local tests only",
        }

        card = profile.make_project_card(project, 0)
        ET.fromstring(card)

        self.assertIn("&lt;script&gt;", card)
        self.assertNotIn("<script>", card)


class ProfileContentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = profile.load_config(
            Path(__file__).resolve().parents[1] / "config" / "profile.json"
        )

    def test_profile_links_use_public_contact_and_resume_urls(self) -> None:
        readme = profile.markdown_readme(self.profile)

        self.assertIn(f'href="{self.profile["portfolio"]}"', readme)
        self.assertIn(f'href="{self.profile["linkedin"]}"', readme)
        self.assertIn(f'href="{self.profile["resume"]}"', readme)
        self.assertIn(f'href="mailto:{self.profile["contact_email"]}"', readme)
        self.assertIn(
            'href="https://mail.google.com/mail/?view=cm&amp;fs=1&amp;to=pasupuleticharan1234%40gmail.com"',
            readme,
        )
        self.assertIn(">Email</a>", readme)
        self.assertIn(">Gmail</a>", readme)
        self.assertNotIn(">Contact</a>", readme)
        link_labels = ["GitHub", "Portfolio", "LinkedIn", "Resume", "Email", "Gmail"]
        link_positions = [readme.index(f">{label}</a>") for label in link_labels]
        self.assertEqual(link_positions, sorted(link_positions))
        self.assertIn(f'alt="Introduction: {self.profile["about"]} Availability: {self.profile["availability"]}"', readme)
        self.assertIn(
            "<strong>Career focus:</strong> " + " · ".join(self.profile["career_interests"]),
            readme,
        )

    def test_readme_sections_and_featured_projects_follow_requested_order(self) -> None:
        readme = profile.markdown_readme(self.profile)
        sections = [
            "assets/banner.svg",
            "href=\"https://pasupuleticharanraj.github.io/\"",
            "assets/about.svg",
            "## Featured projects",
            "## Skills",
            "## Education & credentials",
            "## GitHub statistics & recent activity",
            "assets/activity.svg",
            "assets/footer.svg",
        ]
        positions = [readme.index(section) for section in sections]

        self.assertEqual(positions, sorted(positions))
        project_positions = [readme.index(f'### [{project["name"]}]') for project in self.profile["projects"]]
        self.assertEqual(project_positions, sorted(project_positions))
        self.assertEqual(
            [project["name"] for project in self.profile["projects"]],
            ["TasteAI", "RootLens", "FormaData"],
        )
        self.assertEqual(
            [project["repository"] for project in self.profile["projects"]],
            [
                "https://github.com/charan32162/TasteAI",
                "https://github.com/charan32162/RootLens",
                "https://github.com/charan32162/FormaData",
            ],
        )

    def test_education_certifications_and_training_are_distinguished(self) -> None:
        readme = profile.markdown_readme(self.profile)

        self.assertIn(self.profile["education"]["degree"], readme)
        self.assertIn(self.profile["education"]["cgpa"], readme)
        self.assertIn("### Certifications", readme)
        self.assertIn("### Training", readme)
        self.assertIn("Wipro TalentNext — Java Full Stack", readme)
        self.assertNotIn("Wipro TalentNext — Java Full Stack", "\n".join(self.profile["certifications"]))

    def test_project_summaries_include_problem_solution_stack_and_test_limits(self) -> None:
        readme = profile.markdown_readme(self.profile)

        for project in self.profile["projects"]:
            self.assertIn(f'**Problem:** {project["problem"]}', readme)
            self.assertIn(f'**Solution:** {project["description"]}', readme)
            self.assertIn(f'**Stack:** {project["architecture"]}', readme)
            self.assertIn(f'**Evidence and limits:** {project["evidence"]}', readme)

    def test_about_card_and_footer_use_requested_copy(self) -> None:
        about_svg = ET.fromstring(profile.make_about(self.profile))
        about_text = " ".join(about_svg.itertext())
        footer_svg = ET.fromstring(profile.make_footer(self.profile))
        footer_text = " ".join(footer_svg.itertext())

        self.assertIn("INTRO / COMPUTER SCIENCE 2026", about_text)
        self.assertIn(self.profile["about"], about_text)
        self.assertIn(self.profile["availability"], about_text)
        self.assertIn(self.profile["footer"], footer_text)

    def test_generated_readme_matches_profile_and_uses_general_it_positioning(self) -> None:
        readme = profile.markdown_readme(self.profile)

        committed_readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
            encoding="utf-8"
        )
        self.assertEqual(readme, committed_readme)
        self.assertIn(self.profile["about"], readme)
        self.assertIn(self.profile["footer"], readme)
        preview_path = Path(__file__).resolve().parents[1] / "preview.html"
        if preview_path.exists():
            preview = preview_path.read_text(encoding="utf-8")
            self.assertIn(self.profile["headline"], preview)
            self.assertIn(self.profile["tagline"], preview)
            self.assertIn(self.profile["about"], preview)
            self.assertIn(self.profile["footer"], preview)


class WorkflowConfigurationTests(unittest.TestCase):
    def test_daily_and_manual_refresh_use_only_the_repository_token(self) -> None:
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "update-profile.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn('cron: "17 3 * * *"', workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("contents: write", workflow)
        self.assertIn("GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}", workflow)
        self.assertNotIn("PAT", workflow)


if __name__ == "__main__":
    unittest.main()
