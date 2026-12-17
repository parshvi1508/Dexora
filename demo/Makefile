.PHONY: demo seed clean-seed setup check

# Full local demo: start services, run agent, show results
demo: check
	@echo ""
	@echo "Starting Dexora demo..."
	@echo ""
	python -m demo.run_agent

# Seed deployed DB with pre-computed demo data
seed:
	python -m demo.seed_data

# Remove seeded data from DB
clean-seed:
	python -m demo.seed_data --clean

# Install demo dependencies
setup:
	pip install langchain langchain-community langchain-groq langchain-text-splitters \
		faiss-cpu sentence-transformers

# Check prerequisites
check:
	@python -c "import langchain; print('[OK] langchain', langchain.__version__)" 2>/dev/null || \
		(echo "[ERROR] Run 'make -f demo/Makefile setup' first" && exit 1)
	@python -c "import os; assert os.environ.get('GROQ_API_KEY'), 'GROQ_API_KEY not set'" 2>/dev/null || \
		(echo "[ERROR] Set GROQ_API_KEY env var" && exit 1)
	@python -c "import os; assert os.environ.get('DEXORA_API_KEY'), 'DEXORA_API_KEY not set'" 2>/dev/null || \
		(echo "[ERROR] Set DEXORA_API_KEY env var" && exit 1)
	@echo "[OK] Prerequisites met"
