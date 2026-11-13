import os
import tempfile

# app 모듈을 불러오기 전에 설정해야 한다 (설정과 DB 연결이 import 시점에 만들어진다).
_tmp = tempfile.mkdtemp(prefix="blog-auto-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["AI_PROVIDER"] = "fake"
