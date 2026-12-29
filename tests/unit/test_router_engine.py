"""Tests for complexity classifier / inference router per SPEC 06."""

from dexora.server.engines.router import ComplexityClassifier


class TestComplexityClassifier:
    def setup_method(self) -> None:
        self.classifier = ComplexityClassifier()

    def test_simple_query(self) -> None:
        result = self.classifier.classify("What is Python?")
        assert result.score <= 2
        assert result.recommended_model == "small"

    def test_complex_query(self) -> None:
        result = self.classifier.classify(
            "Compare and explain the trade-offs between distributed "
            "architecture patterns. How do you optimize for scalability "
            "and performance in a concurrent system? What are the "
            "implementation challenges?"
        )
        assert result.score >= 3

    def test_caching(self) -> None:
        r1 = self.classifier.classify("test query")
        r2 = self.classifier.classify("test query")
        assert r1 is r2

    def test_score_range(self) -> None:
        for text in ["hi", "explain distributed systems architecture in detail"]:
            result = self.classifier.classify(text)
            assert 1 <= result.score <= 5

    def test_level_mapping(self) -> None:
        result = self.classifier.classify("hello")
        assert result.level in ("trivial", "simple", "moderate", "complex", "expert")
        assert result.recommended_model in ("small", "medium", "large")

    def test_multiple_questions(self) -> None:
        result = self.classifier.classify(
            "What is X? How does Y work? Why is Z important? Can you compare A and B?"
        )
        assert result.score >= 2


class TestCodeDetection:
    def setup_method(self) -> None:
        self.classifier = ComplexityClassifier()

    def test_python_code(self) -> None:
        result = self.classifier.classify(
            "```python\ndef foo():\n    pass\n```\nExplain this function"
        )
        assert result.score >= 2

    def test_function_signature(self) -> None:
        result = self.classifier.classify(
            "What does function calculateTax(income) do in my codebase?"
        )
        assert result.score >= 2

    def test_sql_query(self) -> None:
        result = self.classifier.classify(
            "Optimize this: SELECT users.name FROM users JOIN orders ON users.id = orders.user_id"
        )
        assert result.score >= 2

    def test_no_code_simple(self) -> None:
        result = self.classifier.classify("What time is it?")
        assert result.score <= 2


class TestMultiHop:
    def setup_method(self) -> None:
        self.classifier = ComplexityClassifier()

    def test_sequential_steps(self) -> None:
        result = self.classifier.classify(
            "First, fetch the data from the API. Then, transform it. Finally, store it in the database."
        )
        assert result.score >= 2

    def test_step_numbers(self) -> None:
        result = self.classifier.classify(
            "Step 1: install deps. Step 2: configure env. Step 3: deploy."
        )
        assert result.score >= 2


class TestDomainSpecificity:
    def setup_method(self) -> None:
        self.classifier = ComplexityClassifier()

    def test_jargon_heavy(self) -> None:
        result = self.classifier.classify(
            "Explain kubernetes microservices with sharding and replication consensus"
        )
        assert result.score >= 2

    def test_ml_jargon(self) -> None:
        result = self.classifier.classify(
            "How does backpropagation through the transformer attention with gradient normalization work?"
        )
        assert result.score >= 2

    def test_no_jargon(self) -> None:
        result = self.classifier.classify("Tell me a joke")
        assert result.score <= 2


class TestDetailedMode:
    def test_features_returned(self) -> None:
        clf = ComplexityClassifier(detailed=True)
        result = clf.classify("Compare distributed architecture patterns")
        assert result.features is not None
        assert "token_count" in result.features
        assert "reasoning_depth" in result.features
        assert "code_presence" in result.features
        assert "multi_hop" in result.features
        assert "domain_specificity" in result.features

    def test_classify_detailed_method(self) -> None:
        clf = ComplexityClassifier()
        result = clf.classify_detailed("hello world")
        assert result.features is not None


class TestRouterStress:
    def setup_method(self) -> None:
        self.classifier = ComplexityClassifier()

    def test_1000_prompts_fast(self) -> None:
        """1000 classifications should complete (rule-based = fast)."""
        for i in range(1000):
            result = self.classifier.classify(f"query number {i} about topic {i % 10}")
            assert 1 <= result.score <= 5

    def test_empty_string(self) -> None:
        result = self.classifier.classify("")
        assert result.score == 1

    def test_very_long_input(self) -> None:
        text = "word " * 5000
        result = self.classifier.classify(text)
        assert result.score >= 2


def test_no_input_freezes_the_classifier() -> None:
    """It runs on the event loop: 1,600 spaces after SELECT once blocked the server for 13 s."""
    import time

    clf = ComplexityClassifier(detailed=True)
    started = time.perf_counter()
    for text in ("SELECT" + " " * 4090, "SELECT " * 585, "a" * 4096, "a." * 2048, "first " * 680):
        clf.classify(text)
    assert time.perf_counter() - started < 2
    for text in ("SELECT id FROM users", "select  a,\tb  from t", "call client.send(x)"):
        assert clf.classify(text).features["code_presence"] > 0
