"""Start the Paperdesk web application on the configured host and port."""
import os
import uvicorn

if __name__ == "__main__":
    uvicorn.run("server:create_app",factory=True,host=os.getenv("HOST","127.0.0.1"),port=int(os.getenv("PORT","8000")))
