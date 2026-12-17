from locust import HttpUser, between, task  # type: ignore[import-not-found]


class ShopperUser(HttpUser):
    wait_time = between(1, 3)

    @task(2)
    def health(self):
        self.client.get("/health")

    @task(1)
    def login_and_catalog(self):
        res = self.client.post(
            "/api/v1/auth/login",
            json={
                "tenant_id": "demo-store",
                "email": "priya@loom.demo",
                "password": "shopper-demo-pass-2026",
            },
        )
        if res.status_code == 200:
            token = res.json()["access_token"]
            self.client.get(
                "/api/v1/products?limit=10",
                headers={"Authorization": f"Bearer {token}"},
            )
