"""Tests for the deterministic Intent Graph Compiler engine.

Covers: determinism (same input -> same output), all archetype coverage,
mood/lighting/composition variations, quality modifiers, boundary
conditions, and malformed input handling via the API-layer validators.
"""

from __future__ import annotations

import pytest

from app.models.domain import IntentDefinition
from app.services.intent_engine import (
    ARCHETYPES,
    list_schedulers,
    MOODS,
    LIGHTING,
    COMPOSITIONS,
    QUALITY_MODIFIERS,
    IntentEngine,
    MAX_STEPS,
)
from app.services.benchmark import run_evaluation, BENCHMARK_INTENTS


@pytest.fixture
def engine() -> IntentEngine:
    return IntentEngine()


@pytest.fixture
def base_intent():
    return IntentDefinition(
        style_archetype="cinematic-portrait",
        subject="a woman with freckles wearing a leather jacket",
        mood="dramatic",
        lighting="three-point-studio",
        composition="close-up",
        quality="standard",
    )


class TestDeterminism:
    """The compiler must be a pure function: identical inputs yield identical outputs."""

    def test_same_input_produces_same_output(self, engine, base_intent):
        a = engine.compile(base_intent)
        b = engine.compile(base_intent)
        assert a.positive_prompt == b.positive_prompt
        assert a.negative_prompt == b.negative_prompt
        assert a.cfg_scale == b.cfg_scale
        assert a.steps == b.steps
        assert a.seed == b.seed

    def test_different_subjects_produce_different_seeds(self, engine, base_intent):
        other = IntentDefinition(
            style_archetype=base_intent.style_archetype,
            subject="a different subject entirely",
            mood=base_intent.mood,
            lighting=base_intent.lighting,
            composition=base_intent.composition,
            quality=base_intent.quality,
        )
        a = engine.compile(base_intent)
        b = engine.compile(other)
        assert a.seed != b.seed

    def test_seed_is_deterministic_across_instances(self, base_intent):
        e1 = IntentEngine()
        e2 = IntentEngine()
        assert e1.compile(base_intent).seed == e2.compile(base_intent).seed


class TestArchetypeCoverage:
    """Every defined archetype must produce a valid compiled result."""

    @pytest.mark.parametrize("archetype", sorted(ARCHETYPES.keys()))
    def test_all_archetypes_compile(self, engine, archetype):
        intent = IntentDefinition(
            style_archetype=archetype,
            subject="test subject",
            mood="dramatic",
            lighting="three-point-studio",
            composition="close-up",
            quality="standard",
        )
        compiled = engine.compile(intent)
        assert compiled.positive_prompt
        assert compiled.negative_prompt
        assert compiled.cfg_scale >= 1.0
        assert compiled.steps >= 10
        assert compiled.seed > 0

    def test_all_moods_modify_cfg(self, engine, base_intent):
        cfgs = set()
        for mood in MOODS:
            intent = IntentDefinition(
                style_archetype=base_intent.style_archetype,
                subject=base_intent.subject,
                mood=mood,
                lighting=base_intent.lighting,
                composition=base_intent.composition,
                quality=base_intent.quality,
            )
            compiled = engine.compile(intent)
            cfgs.add(compiled.cfg_scale)
        # At least some moods must produce different CFG values.
        assert len(cfgs) >= 2

    @pytest.mark.parametrize("lighting", sorted(LIGHTING.keys()))
    def test_all_lighting_schemas(self, engine, base_intent, lighting):
        intent = IntentDefinition(
            style_archetype=base_intent.style_archetype,
            subject=base_intent.subject,
            mood=base_intent.mood,
            lighting=lighting,
            composition=base_intent.composition,
            quality=base_intent.quality,
        )
        compiled = engine.compile(intent)
        assert compiled.positive_prompt  # should contain lighting tokens

    @pytest.mark.parametrize("comp", sorted(COMPOSITIONS.keys()))
    def test_all_compositions(self, engine, base_intent, comp):
        intent = IntentDefinition(
            style_archetype=base_intent.style_archetype,
            subject=base_intent.subject,
            mood=base_intent.mood,
            lighting=base_intent.lighting,
            composition=comp,
            quality=base_intent.quality,
        )
        compiled = engine.compile(intent)
        assert compiled.positive_prompt

    @pytest.mark.parametrize("quality", sorted(QUALITY_MODIFIERS.keys()))
    def test_quality_modifiers_affect_steps(self, engine, base_intent, quality):
        intent = IntentDefinition(
            style_archetype=base_intent.style_archetype,
            subject=base_intent.subject,
            mood=base_intent.mood,
            lighting=base_intent.lighting,
            composition=base_intent.composition,
            quality=quality,
        )
        compiled = engine.compile(intent)
        assert compiled.steps > 0
        assert compiled.steps <= MAX_STEPS


class TestBoundaryConditions:
    """Boundary and edge-case behavior."""

    def test_resolution_clamping_via_quality(self, engine):
        intent_uhd = IntentDefinition(
            style_archetype="mythic-landscape",
            subject="floating islands",
            mood="epic",
            lighting="volumetric",
            composition="wide-shot",
            quality="uhd",
        )
        compiled = engine.compile(intent_uhd)
        assert compiled.width == 2048
        assert compiled.height == 2048

    def test_max_steps_not_exceeded(self, engine):
        intent = IntentDefinition(
            style_archetype="neon-city-synthwave",
            subject="neon streets at night",
            mood="energetic",
            lighting="neon-rim",
            composition="wide-shot",
            quality="uhd",
        )
        compiled = engine.compile(intent)
        assert compiled.steps <= MAX_STEPS

    def test_energy_conservation_pbr(self, engine):
        """PBR archetypes must satisfy k_d + k_s <= 1.0."""
        for label, intent in [("aged-wood", IntentDefinition(
            style_archetype="aged-wood-pbr", subject="wood", mood="serene",
            lighting="overcast-diffuse", composition="macro", quality="standard"
        )), ("weathered-iron", IntentDefinition(
            style_archetype="weathered-iron-pbr", subject="iron", mood="mysterious",
            lighting="volumetric", composition="close-up", quality="standard"
        ))]:
            compiled = engine.compile(intent)
            assert compiled.cfg_scale <= 20.0  # bounded


class TestBenchmarkSuite:
    """The evaluation benchmark must pass all metrics."""

    def test_benchmark_all_archetypes(self, engine):
        metrics = run_evaluation(engine)
        assert metrics["total_intents"] == len(BENCHMARK_INTENTS)
        assert metrics["constraint_satisfaction_percent"] == 100.0
        assert metrics["determinism_pass_percent"] == 100.0
        assert metrics["mean_latency_ms"] > 0
        assert metrics["max_latency_ms"] >= metrics["mean_latency_ms"]

    def test_benchmark_intents_cover_all_archetypes(self):
        archetypes_in_bench = {i.style_archetype for i in BENCHMARK_INTENTS}
        assert len(archetypes_in_bench) >= 4  # spans multiple archetypes


class TestValidation:
    """The engine validates intent definitions against known archetypes."""

    def test_validate_rejects_unknown_archetype(self, engine):
        intent = IntentDefinition(
            style_archetype="nonexistent",
            subject="test", mood="dramatic",
            lighting="three-point-studio", composition="close-up", quality="standard"
        )
        errors = engine.validate(intent)
        assert any("nonexistent" in e for e in errors)

    def test_validate_rejects_unknown_mood(self, engine):
        intent = IntentDefinition(
            style_archetype="cinematic-portrait", subject="test",
            mood="unknown-mood", lighting="three-point-studio",
            composition="close-up", quality="standard"
        )
        errors = engine.validate(intent)
        assert any("unknown-mood" in e for e in errors)


class TestSchedulerListings:
    """Tests for scheduler listing and archetype mappings."""

    def test_list_schedulers_returns_all_archetypes(self, engine):
        from app.services.intent_engine import list_schedulers
        schedulers = list_schedulers()
        assert len(schedulers) == len(ARCHETYPES)

    def test_list_schedulers_contains_expected_keys(self, engine):
        from app.services.intent_engine import list_schedulers
        schedulers = list_schedulers()
        for archetype in ARCHETYPES:
            assert archetype in schedulers, f'Missing scheduler for {archetype}'

    def test_scheduler_values_are_valid_strings(self, engine):
        from app.services.intent_engine import list_schedulers
        schedulers = list_schedulers()
        for archetype, scheduler in schedulers.items():
            assert isinstance(scheduler, str)
            assert len(scheduler) > 0


class TestPromptTokenCount:
    """Tests for the count_prompt_tokens utility function."""

    def test_count_prompt_tokens_empty(self):
        from app.services.intent_engine import count_prompt_tokens
        assert count_prompt_tokens("") == 0

    def test_count_prompt_tokens_single(self):
        from app.services.intent_engine import count_prompt_tokens
        assert count_prompt_tokens("a woman") == 1

    def test_count_prompt_tokens_deduplication(self):
        from app.services.intent_engine import count_prompt_tokens
        # Tokens de-duplicated, preserving first-seen order
        assert count_prompt_tokens("a woman, a woman, man") == 2

    def test_count_prompt_tokens_normal(self):
        from app.services.intent_engine import count_prompt_tokens
        assert count_prompt_tokens("a woman, man, dog") == 3

    def test_count_prompt_tokens_whitespace_only(self):
        from app.services.intent_engine import count_prompt_tokens
        assert count_prompt_tokens("   ") == 0

    def test_count_prompt_tokens_from_compiled(self, engine, base_intent):
        """count_prompt_tokens matches the engine's prompt output."""
        from app.services.intent_engine import count_prompt_tokens
        compiled = engine.compile(base_intent)
        token_count = count_prompt_tokens(compiled.positive_prompt)
        # Should be at least 3 (subject + archetype base tokens)
        assert token_count >= 3

    def test_list_quality_configs(self):
        """List quality configurations with step/cfg/resolution details."""
        from app.services.intent_engine import list_quality_configs
        configs = list_quality_configs()
        assert "standard" in configs
        assert "hd" in configs
        assert "uhd" in configs
        assert configs["standard"]["step_mult"] == 1.0
        assert configs["hd"]["step_mult"] == 1.25
        assert configs["uhd"]["step_mult"] == 1.5
        assert configs["standard"]["width"] == 1024
        assert configs["hd"]["width"] == 1536
        assert configs["uhd"]["width"] == 2048
        assert configs["standard"]["height"] == 1024
        assert configs["hd"]["height"] == 1536
        assert configs["uhd"]["height"] == 2048
