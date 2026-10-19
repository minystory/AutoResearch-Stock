PostgreSQL 분석 저장소. src/database/models.py의 3개 저널 테이블(signal_daily, paper_trade, market_event), scripts/sync_journal.py(멱등 동기화), alembic 리비전 0001로 구성된다. 런타임 원천인 NAS JSON을 오프라인으로 적재한다.
