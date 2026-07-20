# OSS接口
POST /storage/objects：multipart 上传文件
GET /storage/objects：按前缀分页查询，最大每页 1000 条
空 prefix 会查询 OBJECT_STORAGE_PREFIX 下全部对象（当前为 video-agent/）
# 启动后端

uv run python backend/src/main.py -m http -p 5000

# 上传
curl.exe -X POST http://127.0.0.1:5000/storage/objects `
  -F "file=@C:\Users\Administrator\Desktop\待办清单.txt" `
  -F "key=manual-tests/todo-list.txt"

# 查询第一页
curl.exe "http://127.0.0.1:5000/storage/objects?prefix=manual-tests/&max_keys=100"

# 下一页：使用上一响应的 next_continuation_token
curl.exe "http://127.0.0.1:5000/storage/objects?prefix=manual-tests/&continuation_token=xxx&max_keys=100"