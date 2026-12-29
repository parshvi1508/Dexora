"""Labeled test set: 200 prompts with expected complexity scores.
Router accuracy target: >80% on this set.
Accuracy = prediction within ±1 of expected score."""

from dexora.server.engines.router import ComplexityClassifier

LABELED_SET: list[tuple[str, int]] = [
    # Score 1: trivial
    ("Hi", 1),
    ("Hello", 1),
    ("Thanks", 1),
    ("Yes", 1),
    ("No", 1),
    ("Ok", 1),
    ("What time is it?", 1),
    ("How are you?", 1),
    ("Tell me a joke", 1),
    ("What is 2+2?", 1),
    ("Name a color", 1),
    ("Say hello", 1),
    ("What day is it?", 1),
    ("Goodbye", 1),
    ("Help", 1),
    ("What is your name?", 1),
    ("Translate hello to Spanish", 1),
    ("Define gravity", 1),
    ("What is the sun?", 1),
    ("How old is the earth?", 1),
    ("What is water made of?", 1),
    ("Name three fruits", 1),
    ("What color is the sky?", 1),
    ("Is it raining?", 1),
    ("How many days in a week?", 1),
    ("What is HTML?", 1),
    ("Name a programming language", 1),
    ("What does CPU stand for?", 1),
    ("Who invented the telephone?", 1),
    ("What is the capital of France?", 1),
    ("Spell 'necessary'", 1),
    ("What is an integer?", 1),
    ("Define variable", 1),
    ("What is a list?", 1),
    ("Name a database", 1),
    ("What is JSON?", 1),
    ("What is an API?", 1),
    ("How many bits in a byte?", 1),
    ("What is Linux?", 1),
    ("Define algorithm", 1),
    ("What is a string?", 1),
    ("Name a fruit", 1),
    ("How many months in a year?", 1),
    ("What is the ocean?", 1),
    ("Spell 'hello'", 1),
    ("What is addition?", 1),
    ("Name a country", 1),
    ("What is a book?", 1),
    ("How do you say yes in French?", 1),
    ("What is rain?", 1),
    # Score 2: simple
    ("Explain what Python is and why it is popular", 2),
    ("What are the basic data types in JavaScript?", 2),
    ("How do you create a list in Python?", 2),
    ("What is the difference between GET and POST?", 2),
    ("How do you install a package with pip?", 2),
    ("What is a for loop?", 2),
    ("Explain what a function is in programming", 2),
    ("What is an if statement?", 2),
    ("How do you read a file in Python?", 2),
    ("What is a dictionary in Python?", 2),
    ("How do you sort a list?", 2),
    ("What is CSS used for?", 2),
    ("Explain HTTP status codes", 2),
    ("What is a class in object-oriented programming?", 2),
    ("How do you handle errors in Python?", 2),
    ("What is a REST API?", 2),
    ("Explain what Git is", 2),
    ("How do you create a branch in Git?", 2),
    ("What is a virtual environment?", 2),
    ("Explain what Docker does", 2),
    ("What is a primary key in a database?", 2),
    ("How do you join tables in SQL?", 2),
    ("What is the difference between SQL and NoSQL?", 2),
    ("Explain what a webhook is", 2),
    ("What is an environment variable?", 2),
    ("How do you deploy a web app?", 2),
    ("What is a CDN?", 2),
    ("Explain what caching means", 2),
    ("What is a load balancer?", 2),
    ("How does DNS work?", 2),
    ("What is OAuth?", 2),
    ("Explain what JWT tokens are", 2),
    ("What is CORS?", 2),
    ("How do you write a unit test?", 2),
    ("What is CI/CD?", 2),
    ("Explain what a container is", 2),
    ("What is an ORM?", 2),
    ("How do you use async/await in Python?", 2),
    ("What is a middleware?", 2),
    ("Explain what a microservice is", 2),
    ("What is an event loop?", 2),
    ("How do you create a database in PostgreSQL?", 2),
    ("What is a foreign key?", 2),
    ("Explain what a proxy server is", 2),
    ("What is the difference between HTTP and HTTPS?", 2),
    ("How do you write a function in JavaScript?", 2),
    ("What is a stack data structure?", 2),
    ("Explain what an index is in a database", 2),
    ("What is a lambda function?", 2),
    ("How do you handle exceptions in Java?", 2),
    ("What is a queue data structure?", 2),
    ("Explain what recursion is", 2),
    ("What is a hash table?", 2),
    ("How do you use regular expressions?", 2),
    ("What is the purpose of a Dockerfile?", 2),
    ("Explain what an abstract class is", 2),
    ("What is dependency injection?", 2),
    ("How do you create a REST endpoint?", 2),
    ("What is a linked list?", 2),
    ("Explain what polymorphism means in programming", 2),
    # Score 3: moderate
    (
        "Explain the difference between TCP and UDP and when to use each. How does the handshake work?",
        3,
    ),
    (
        "How do you design a database schema for a blog with users, posts, and comments? What indexes would you add?",
        3,
    ),
    (
        "What are the pros and cons of using PostgreSQL vs MongoDB for a real-time analytics platform?",
        3,
    ),
    (
        "Explain how connection pooling works in asyncpg and what parameters to tune for performance.",
        3,
    ),
    (
        "How would you implement rate limiting for an API? Compare token bucket vs sliding window approaches.",
        3,
    ),
    (
        "Explain the CAP theorem and how it applies to distributed databases. Give examples of each tradeoff.",
        3,
    ),
    (
        "How do you implement pagination in a REST API? Compare cursor-based vs offset approaches.",
        3,
    ),
    (
        "What is the observer pattern and how would you implement it in Python? Give a pub/sub example.",
        3,
    ),
    (
        "How does garbage collection work in Python? What are reference cycles and how are they handled?",
        3,
    ),
    (
        "Explain the difference between processes, threads, and coroutines. When would you use each?",
        3,
    ),
    ("How would you implement a task queue without Celery? Compare Redis-based approaches.", 3),
    ("What is database sharding and when should you use it? What are the tradeoffs?", 3),
    ("Explain how WebSocket connections work and how to handle reconnection and backpressure.", 3),
    (
        "How do you implement authentication with API keys? What are the security considerations?",
        3,
    ),
    ("Compare FastAPI, Flask, and Django for building a REST API. What are the tradeoffs?", 3),
    ("How do you implement a circuit breaker pattern for external API calls?", 3),
    ("Explain how database migrations work and best practices for zero-downtime migrations.", 3),
    (
        "How would you design a caching strategy with Redis? Compare write-through vs write-behind.",
        3,
    ),
    ("What is eventual consistency and how do you handle it in a distributed system?", 3),
    ("How do you implement structured logging and what fields should every log entry have?", 3),
    ("Explain how JSONB indexing works in PostgreSQL and when to use GIN vs GiST indexes.", 3),
    ("How do you implement graceful shutdown for a FastAPI server with background tasks?", 3),
    ("What is the strategy pattern and how does it differ from the template method pattern?", 3),
    (
        "How do you handle database connection failures with retry logic and exponential backoff?",
        3,
    ),
    ("Explain how Python's asyncio event loop works under the hood.", 3),
    ("How would you implement a simple search engine with TF-IDF scoring?", 3),
    ("What are the security best practices for storing API keys in a production system?", 3),
    ("How do you implement real-time notifications using server-sent events vs WebSockets?", 3),
    ("Explain the difference between optimistic and pessimistic locking in databases.", 3),
    ("How do you design a monitoring system with alerting for a production API?", 3),
    # Score 4: complex
    (
        "Design a complete observability platform that ingests traces from multiple AI agents, computes XAI attributions using perturbation analysis, detects drift using KL divergence on attribution distributions, and routes inference to the cheapest capable model. How would you architect this for <100ms p99 latency at 50 concurrent agents?",
        4,
    ),
    (
        "Implement a distributed consensus algorithm for a 5-node cluster. Compare Raft vs Paxos. How do you handle split-brain scenarios? What are the performance implications of different quorum sizes?",
        4,
    ),
    (
        "Design a real-time recommendation engine that handles 10K requests per second. How do you balance between collaborative filtering and content-based approaches? What is the architecture for feature serving, model inference, and A/B testing?",
        4,
    ),
    (
        "Explain how to build a custom query optimizer for a columnar database. How do you implement cost-based optimization, join ordering, and predicate pushdown? What data structures are used for statistics?",
        4,
    ),
    (
        "Design a multi-tenant SaaS platform with per-tenant data isolation, rate limiting, and billing. How do you handle schema-per-tenant vs shared schema? What are the tradeoffs for scaling to 10K tenants?",
        4,
    ),
    (
        "Implement a custom garbage collector for a language runtime. Compare mark-and-sweep, generational, and concurrent approaches. How do you minimize pause times?",
        4,
    ),
    (
        "Design an end-to-end ML pipeline for training, evaluation, and serving a large language model. How do you handle distributed training, model parallelism, and efficient inference with KV cache?",
        4,
    ),
    (
        "Explain how to implement a lock-free concurrent data structure. Compare CAS-based approaches with hazard pointers. What are the ABA problem and memory reclamation challenges?",
        4,
    ),
    (
        "Design a system for detecting and mitigating prompt injection attacks across multiple AI agents. How do you balance security with usability? What are the architectural components?",
        4,
    ),
    (
        "Implement a custom serialization format optimized for time-series data. Compare with Protocol Buffers and MessagePack. How do you handle schema evolution and backward compatibility?",
        4,
    ),
    (
        "Design a distributed tracing system that handles 1M spans per second. How do you implement sampling strategies, tail-based sampling, and efficient storage with time-based partitioning?",
        4,
    ),
    (
        "Explain how to build a compiler frontend: lexing, parsing, semantic analysis, and type checking. How do you handle error recovery and produce good error messages?",
        4,
    ),
    (
        "Design a real-time collaboration system like Google Docs. Compare OT vs CRDT approaches. How do you handle conflict resolution, presence, and offline editing?",
        4,
    ),
    (
        "Implement a custom memory allocator optimized for a specific workload. Compare slab allocation, buddy system, and arena allocation. When would you use each?",
        4,
    ),
    (
        "Design a chaos engineering platform that can inject failures into a distributed system. How do you safely blast-radius limit experiments? What observability do you need?",
        4,
    ),
    (
        "Explain how to implement a custom database index structure. Compare B-trees, LSM trees, and adaptive radix trees. What are the read/write amplification tradeoffs?",
        4,
    ),
    (
        "Design a secure multi-party computation protocol for privacy-preserving ML. How do you handle secret sharing, garbled circuits, and performance optimization?",
        4,
    ),
    (
        "Implement an incremental computation framework. How do you track dependencies, handle diamond dependencies, and optimize recomputation? Compare with React's reconciliation.",
        4,
    ),
    (
        "Design a system for automatic schema migration across 1000 database shards with zero downtime. How do you handle rollback, data backfill, and consistency?",
        4,
    ),
    (
        "Explain how to build a custom profiler that measures CPU, memory, and I/O with minimal overhead. How do you implement sampling-based profiling and flame graph generation?",
        4,
    ),
    # Score 3 (continued): moderate
    (
        "How do you implement blue-green deployment with zero downtime? What are the database migration concerns?",
        3,
    ),
    (
        "Explain how to build a simple recommendation engine using collaborative filtering. What data structures?",
        3,
    ),
    (
        "How would you design an API gateway that handles authentication, rate limiting, and request routing?",
        3,
    ),
    (
        "Compare event sourcing vs traditional CRUD for a banking application. What are the consistency tradeoffs?",
        3,
    ),
    (
        "How do you implement a pub/sub system using Redis? Compare with a dedicated message broker like RabbitMQ.",
        3,
    ),
    (
        "Explain how to design a URL shortener service. What are the considerations for collision handling and analytics?",
        3,
    ),
    (
        "How would you implement a distributed lock using Redis? What happens during network partitions?",
        3,
    ),
    (
        "Compare different approaches to implementing full-text search: PostgreSQL tsvector, Elasticsearch, or Meilisearch.",
        3,
    ),
    (
        "How do you design a notification system that supports email, SMS, and push notifications with retry logic?",
        3,
    ),
    (
        "Explain how to implement a simple A/B testing framework. How do you ensure statistical significance?",
        3,
    ),
    # Score 4 (continued): complex
    (
        "Design a real-time fraud detection system that processes 100K transactions per second. How do you combine rule-based detection with ML models? What is the architecture for feature computation, model serving, and alert routing? How do you handle concept drift?",
        4,
    ),
    (
        "Implement a custom container runtime from scratch. How do you handle namespaces, cgroups, overlay filesystems, and networking? What are the security implications of each isolation mechanism?",
        4,
    ),
    (
        "Design a geo-distributed database with multi-region writes and conflict resolution. How do you implement CRDTs for automatic merging? What are the latency tradeoffs between strong and eventual consistency?",
        4,
    ),
    (
        "Explain how to build a custom static analysis tool for detecting security vulnerabilities. How do you implement taint analysis, control flow graphs, and interprocedural analysis? What are the false positive tradeoffs?",
        4,
    ),
    (
        "Design a data pipeline that ingests 1TB per day from multiple sources, transforms it with schema evolution support, and serves it for both batch analytics and real-time dashboards. How do you handle late data and exactly-once semantics?",
        4,
    ),
    (
        "Implement a custom network protocol optimized for real-time multiplayer gaming. How do you handle UDP reliability, state synchronization, lag compensation, and cheat detection? What are the bandwidth optimization strategies?",
        4,
    ),
    (
        "Design a machine learning feature store that supports both batch and real-time feature computation. How do you handle feature versioning, point-in-time correctness, and serving latency requirements?",
        4,
    ),
    (
        "Explain how to build a custom distributed file system. How do you handle metadata management, data placement, replication, and failure recovery? Compare your approach with HDFS and Ceph.",
        4,
    ),
    (
        "Design an auto-scaling system that predicts traffic patterns and pre-scales infrastructure. How do you implement the prediction model, scaling policies, and cost optimization? What are the failure modes?",
        4,
    ),
    (
        "Implement a custom query language and its interpreter for a domain-specific application. How do you design the grammar, implement parsing, type checking, and optimization? What are the extensibility considerations?",
        4,
    ),
    # Score 5: expert
    (
        "Design and implement a complete distributed database from scratch. Cover the storage engine (LSM tree with leveled compaction), query optimizer (cost-based with histogram statistics), transaction manager (MVCC with serializable isolation using SSI), replication (Raft consensus with learner nodes), and query execution (vectorized with SIMD). How do you handle cross-shard transactions with 2PC? What are the formal correctness guarantees? Prove the linearizability of your read path.",
        5,
    ),
    (
        "Implement a formally verified consensus protocol using TLA+ specifications. Design the protocol to handle Byzantine failures with optimal resilience (3f+1). Prove safety and liveness properties. Then implement it in a production system with exactly-once semantics, handling network partitions, message reordering, and crash recovery. How do you bridge the gap between the formal model and implementation?",
        5,
    ),
    (
        "Design a custom hardware-aware ML compiler that maps transformer models to heterogeneous compute (GPU + TPU + CPU). Implement operator fusion, memory planning with liveness analysis, automatic mixed-precision quantization, and kernel autotuning with Bayesian optimization. How do you handle the NP-hard scheduling problem? What are the tradeoffs between compilation time and runtime performance?",
        5,
    ),
    (
        "Build a distributed stream processing engine from scratch. Implement exactly-once processing semantics, watermarks for event-time processing, state management with incremental checkpointing, and automatic parallelism. How do you handle out-of-order events, late data, and backpressure propagation? Prove the correctness of your watermark algorithm.",
        5,
    ),
    (
        "Design a secure enclave computing platform for confidential AI inference. Implement attestation, secure key management, encrypted computation on encrypted data using homomorphic encryption, and side-channel attack mitigation. How do you verify the correctness of computation without seeing the data? What are the performance implications?",
        5,
    ),
    (
        "Implement a novel garbage collection algorithm that provides bounded pause times (<1ms) for a managed runtime with 100GB heaps. Combine concurrent marking with region-based collection and Sapphire-style reference counting. Prove that your write barrier maintains the tri-color invariant. How do you handle pinned objects and large object allocation?",
        5,
    ),
    (
        "Design a planetary-scale distributed database with multi-region strong consistency. Implement Spanner-style TrueTime-based transactions, multi-Paxos for intra-region replication, and cross-region 2PC. How do you handle clock skew bounds, read-only transactions at scale, and automatic resharding? Prove the external consistency of your timestamp oracle.",
        5,
    ),
    (
        "Build a custom neural architecture search (NAS) framework from scratch. Implement weight-sharing with one-shot evaluation, differentiable search with DARTS-style relaxation, multi-objective optimization (accuracy vs latency vs memory), and hardware-aware search space pruning. How do you handle the search space explosion? What is the theoretical foundation for your search algorithm's convergence?",
        5,
    ),
    (
        "Implement a verifiable computation system where a client can verify the correctness of computation outsourced to untrusted servers. Use interactive proofs, polynomial commitments, and Plonk-style zero-knowledge proofs. How do you amortize the proof generation cost? What is the overhead compared to native computation?",
        5,
    ),
    (
        "Design and implement a complete operating system kernel. Cover virtual memory (multi-level page tables with TLB management), process scheduling (CFS with real-time priority classes), file system (copy-on-write B-tree like Btrfs), network stack (zero-copy with DPDK integration), and device driver framework. How do you handle interrupt coalescing and NUMA-aware allocation? What formal verification approach would you use for the memory subsystem?",
        5,
    ),
    (
        "Design a complete type system for a new programming language that supports dependent types, linear types for resource management, effect types for side-effect tracking, and row polymorphism for extensible records. Prove soundness of the type system using progress and preservation lemmas. How do you implement type inference with higher-rank polymorphism? What are the decidability boundaries?",
        5,
    ),
    (
        "Implement a complete JIT compiler for a dynamic language from scratch. Cover instruction selection (tree pattern matching), register allocation (graph coloring with spilling), inline caching for polymorphic dispatch, on-stack replacement for tier transitions, garbage collector integration with safepoints, and deoptimization with speculative optimization. How do you handle concurrent JIT compilation? What are the tradeoffs between compilation quality and latency?",
        5,
    ),
    (
        "Design a planetary-scale event processing system that handles 10 billion events per day with exactly-once processing, millisecond latency for time-critical events, and petabyte-scale historical replay. Implement custom partitioning for temporal-spatial locality, watermark propagation across federated clusters, and automatic schema evolution with backward and forward compatibility. How do you handle split-brain scenarios across continents? Prove the consistency guarantees of your timestamp oracle under partial failures.",
        5,
    ),
    (
        "Build a complete formal verification framework for concurrent programs from scratch. Implement separation logic for heap reasoning, rely-guarantee for thread interference, and temporal logic for liveness properties. Design a verification condition generator that produces SMT-solvable obligations, and implement counterexample-guided abstraction refinement for automatic property discovery. How do you scale to programs with millions of lines? What are the theoretical completeness limits?",
        5,
    ),
    (
        "Design and implement a complete homomorphic encryption library supporting both BGV and CKKS schemes. Implement number-theoretic transforms for polynomial multiplication, bootstrapping for noise management, SIMD-style batching for throughput, and automatic parameter selection for target security levels. How do you optimize for specific computation circuits? What are the precision-performance tradeoffs for approximate arithmetic? Prove the semantic security under the RLWE assumption.",
        5,
    ),
    (
        "Implement a custom differentiable programming framework from scratch. Cover automatic differentiation (forward and reverse mode), memory-efficient gradient checkpointing, operator fusion with symbolic simplification, distributed training with pipeline and tensor parallelism, mixed-precision training with loss scaling, and custom GPU kernels with Triton. How do you handle higher-order derivatives? What are the correctness guarantees for your AD implementation? Prove convergence for your distributed optimizer.",
        5,
    ),
    (
        "Design a complete network operating system for software-defined networking. Implement a distributed control plane with Raft consensus, a datapath compiler that translates high-level policy to P4 programs, topology discovery with failure detection, traffic engineering with multi-commodity flow optimization, and network verification using symbolic execution. How do you handle the CAP tradeoffs in the control plane? What are the performance implications of consistent vs eventual policy updates?",
        5,
    ),
    (
        "Build a complete RISC-V processor simulator with cycle-accurate modeling. Implement a superscalar out-of-order execution engine with Tomasulo's algorithm, branch prediction with TAGE, memory hierarchy simulation with MSHR tracking, and TLB modeling with page table walks. How do you validate cycle accuracy against real hardware? What are the simulation speed vs accuracy tradeoffs? Implement a custom ISA extension and prove its compatibility with the base ISA.",
        5,
    ),
    (
        "Design a complete quantum computing simulator that supports 40+ qubits with tensor network decomposition. Implement state vector simulation for exact results, matrix product state simulation for weakly entangled circuits, and Clifford simulation for stabilizer circuits. How do you detect and exploit circuit structure for automatic method selection? What are the complexity-theoretic boundaries of classical simulability? Implement noise models for realistic hardware simulation.",
        5,
    ),
    (
        "Implement a complete relational database query optimizer with adaptive execution. Cover cardinality estimation using learned models with distribution drift detection, join ordering using dynamic programming with interesting orders, correlated subquery decorrelation, materialized view matching and rewriting, partial aggregation pushdown, and runtime plan adaptation based on actual cardinalities. How do you handle multi-query optimization for concurrent workloads? Prove the optimality guarantees of your join enumeration algorithm under the ASI assumption.",
        5,
    ),
]

assert len(LABELED_SET) == 200, f"Expected 200, got {len(LABELED_SET)}"


class TestRouterAccuracy:
    def setup_method(self) -> None:
        self.classifier = ComplexityClassifier()

    def test_accuracy_above_80_percent(self) -> None:
        """Router accuracy must be >80% on labeled set (±1 tolerance)."""
        correct = 0
        misses: list[tuple[str, int, int]] = []

        for text, expected in LABELED_SET:
            result = self.classifier.classify(text)
            if abs(result.score - expected) <= 1:
                correct += 1
            else:
                misses.append((text[:60], expected, result.score))

        accuracy = correct / len(LABELED_SET)
        assert accuracy > 0.80, (
            f"Accuracy {accuracy:.2%} < 80%. Misses ({len(misses)}): {misses[:10]}"
        )

    def test_trivial_bucket(self) -> None:
        """Score-1 prompts should classify as 1-2."""
        trivials = [(t, e) for t, e in LABELED_SET if e == 1]
        for text, _ in trivials:
            result = self.classifier.classify(text)
            assert result.score <= 2, f"Trivial '{text[:40]}' got score={result.score}"

    def test_expert_bucket(self) -> None:
        """Score-5 prompts should classify >= 3."""
        experts = [(t, e) for t, e in LABELED_SET if e == 5]
        for text, _ in experts:
            result = self.classifier.classify(text)
            assert result.score >= 3, f"Expert '{text[:40]}' got score={result.score}"

    def test_routing_consistency(self) -> None:
        """Same input always gets same classification."""
        for text, _ in LABELED_SET[:50]:
            r1 = self.classifier.classify(text)
            r2 = self.classifier.classify(text)
            assert r1.score == r2.score
