"""ECS instance-role credentials using IMDSv2, never proxied to an external host."""
import threading
import time
from datetime import datetime
from urllib.parse import quote
import requests
from oss2.credentials import CredentialsProvider, Credentials


class EcsCredentials(CredentialsProvider):
    def __init__(self, role_name):
        self.role_name = role_name
        self.credentials = None
        self.expires_at = 0
        self.lock = threading.Lock()

    def get_credentials(self):
        with self.lock:
            if self.credentials and time.time() < self.expires_at - 600:
                return self.credentials
            with requests.Session() as client:
                client.trust_env = False
                base = 'http://100.100.100.200/latest/'
                token = client.put(base + 'api/token', headers={'X-aliyun-ecs-metadata-token-ttl-seconds': '1800'}, timeout=5)
                token.raise_for_status()
                response = client.get(base + 'meta-data/ram/security-credentials/' + quote(self.role_name, safe=''), headers={'X-aliyun-ecs-metadata-token': token.text}, timeout=5)
                response.raise_for_status()
                data = response.json()
            if data.get('Code') != 'Success':
                raise ValueError('ECS RAM 实例角色凭证获取失败，请检查绑定的角色及元数据访问。')
            self.credentials = Credentials(data['AccessKeyId'], data['AccessKeySecret'], data['SecurityToken'])
            self.expires_at = datetime.fromisoformat(data['Expiration'].replace('Z', '+00:00')).timestamp()
            return self.credentials
