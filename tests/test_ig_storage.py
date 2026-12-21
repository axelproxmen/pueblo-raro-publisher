from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from publisher.ig_storage import InstagramStorageError, stage_for_meta


class InstagramStorageTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "sample.mp4"
        self.body = b"fixture video bytes"
        self.path.write_bytes(self.body)
        self.digest = sha256(self.body)
        env = patch.dict("os.environ", {"PUBLISHER_IG_S3_BUCKET": "publisher-private-staging"})
        env.start()
        self.addCleanup(env.stop)
        self.aws = Mock()
        self.aws.get_public_access_block.return_value = {"PublicAccessBlockConfiguration": {
            "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        }}
        self.aws.generate_presigned_url.return_value = "https://example.invalid/get?signed=fixture"
        self.factory = patch("publisher.ig_storage._client", return_value=self.aws)
        self.client = self.factory.start()
        self.addCleanup(self.factory.stop)

    def stage(self, **kwargs):
        return stage_for_meta(self.path, **{"tenant": "axel-creator", "asset_id": self.digest.hexdigest(), **kwargs})

    def test_signed_get_only_for_scoped_private_asset(self):
        self.aws.put_object.side_effect = lambda **kwargs: self.assertEqual(kwargs["Body"].read(), self.body)
        self.assertEqual(self.stage(), self.aws.generate_presigned_url.return_value)
        put = self.aws.put_object.call_args.kwargs
        self.assertEqual(put["ContentType"], "video/mp4")
        self.assertEqual(put["ServerSideEncryption"], "AES256")
        self.assertEqual(put["ChecksumSHA256"], b64encode(self.digest.digest()).decode("ascii"))
        self.assertNotIn("ACL", put)
        self.assertEqual(put["Key"], "pueblo-raro/instagram/axel-creator/" + self.digest.hexdigest() + ".mp4")
        self.aws.generate_presigned_url.assert_called_once_with(
            "get_object", Params={"Bucket": put["Bucket"], "Key": put["Key"]}, ExpiresIn=900, HttpMethod="GET",
        )

    def test_reject_unapproved_changes_before_cloud_request(self):
        self.path.write_bytes(b"different")
        with self.assertRaisesRegex(InstagramStorageError, "cambió"):
            self.stage()
        self.client.assert_not_called()

    def test_validates_scope_before_cloud_request(self):
        with self.assertRaises(ValueError):
            self.stage(tenant="a/../other")
        with self.assertRaises(ValueError):
            self.stage(asset_id="../../elsewhere")
        self.client.assert_not_called()

    def test_blocks_bucket_without_public_access_blocks(self):
        self.aws.get_public_access_block.return_value = {}
        with self.assertRaisesRegex(InstagramStorageError, "acceso público"):
            self.stage()
        self.aws.put_object.assert_not_called()

    def test_error_is_sanitized_and_never_returns_url(self):
        self.aws.put_object.side_effect = RuntimeError("secret URL or credential")
        with self.assertRaises(InstagramStorageError) as error:
            self.stage()
        self.assertNotIn("secret", str(error.exception))
        self.aws.generate_presigned_url.assert_not_called()
