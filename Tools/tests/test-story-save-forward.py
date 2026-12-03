#!/usr/bin/env python3
"""Verify story save-to-gallery and forward-no-matter-what logic and wiring."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
java_root = root / 'TMessagesProj/src/main/java/org/telegram'

# 1. Verify UI and SendMessagesHelper / StoryEntry wiring.
peer_src = (java_root / 'ui/Stories/PeerStoriesView.java').read_text()
assert 'UserConfig.getInstance(currentAccount).isPremium() || SharedConfig.allowSaveRestrictedMedia' in peer_src, (
    'PeerStoriesView must unlock Save to gallery on non-Premium accounts when allowSaveRestrictedMedia is enabled'
)
assert 'MoagramStoryHelper.resolveStoryFile(currentAccount, storyItem)' in peer_src, (
    'PeerStoriesView StoryEntry.getPath() must resolve story files via MoagramStoryHelper'
)
assert 'MoagramStoryHelper.ensureStoryFile(currentAccount, currentStory.storyItem' in peer_src, (
    'PeerStoriesView must auto-download story files via MoagramStoryHelper.ensureStoryFile'
)
assert 'SharedConfig.allowSaveRestrictedMedia || currentStory.storyItem.pinned || !StoriesUtilities.isExpired' in peer_src, (
    'PeerStoriesView must keep allowShare enabled for expired stories when allowSaveRestrictedMedia is enabled'
)
assert 'R.drawable.msg_forward, getString(R.string.Forward)' in peer_src, (
    'PeerStoriesView overflow menu must expose Forward when allowSaveRestrictedMedia is enabled'
)

send_src = (java_root / 'messenger/SendMessagesHelper.java').read_text()
assert 'MoagramStoryHelper.shouldForwardStoryAsMedia(currentAccount, sendingStory, peer)' in send_src, (
    'SendMessagesHelper must intercept restricted story forwards via MoagramStoryHelper'
)
assert 'MoagramStoryHelper.forwardStoryAsMedia(' in send_src, (
    'SendMessagesHelper must re-upload restricted stories via MoagramStoryHelper.forwardStoryAsMedia'
)

story_entry_src = (java_root / 'ui/Stories/recorder/StoryEntry.java').read_text()
assert 'MoagramStoryHelper.isRestrictedStory(entry.currentAccount, storyItem)' in story_entry_src, (
    'StoryEntry.repostStoryItem must avoid attaching server-rejected fwd_from_story for restricted stories'
)

# 2. Compile and execute production MoagramStoryHelper against lightweight Android/Telegram doubles.
stubs = {
    'android/text/TextUtils': '''public class TextUtils {
        public static boolean isEmpty(CharSequence s) { return s == null || s.length() == 0; }
        public static boolean equals(CharSequence a, CharSequence b) { return a == b || (a != null && a.equals(b)); }
    }''',
    'org/telegram/tgnet/TLObject': 'public class TLObject {}',
    'org/telegram/tgnet/TLRPC': '''public class TLRPC {
        public static class Document extends TLObject {
            public long id;
            public long size;
            public String fileName;
        }
        public static class PhotoSize extends TLObject {
            public String fileName;
        }
        public static class Photo extends TLObject {
            public java.util.ArrayList<PhotoSize> sizes = new java.util.ArrayList<>();
        }
        public static class MessageMedia extends TLObject {
            public Document document;
            public java.util.ArrayList<Document> alt_documents = new java.util.ArrayList<>();
            public Photo photo;
            public Document getDocument() { return document; }
        }
        public static class TL_messageMediaVideoStream extends MessageMedia {}
        public static class MessageEntity extends TLObject {}
        public static class Chat extends TLObject {
            public boolean noforwards;
            public boolean isPublicChat;
        }
    }''',
    'org/telegram/tgnet/tl/TL_stories': '''public class TL_stories {
        public static class StoryItem {
            public int id;
            public long dialogId;
            public boolean isPublic;
            public boolean noforwards;
            public boolean pinned;
            public boolean expired;
            public String attachPath;
            public String caption;
            public java.util.ArrayList<org.telegram.tgnet.TLRPC.MessageEntity> entities = new java.util.ArrayList<>();
            public org.telegram.tgnet.TLRPC.MessageMedia media;
        }
    }''',
    'org/telegram/messenger/SharedConfig': 'public class SharedConfig { public static boolean allowSaveRestrictedMedia = true; }',
    'org/telegram/messenger/FileLog': 'public class FileLog { public static void e(String m) {} public static void e(Throwable t) {} }',
    'org/telegram/messenger/LocaleController': 'public class LocaleController { public static String getString(int id) { return "str"; } }',
    'org/telegram/messenger/R': '''public class R {
        public static class raw { public static final int error = 1; }
        public static class string { public static final int PleaseDownload = 2; }
    }''',
    'org/telegram/messenger/Utilities': '''public class Utilities {
        public interface Callback<T> { void run(T arg); }
    }''',
    'org/telegram/messenger/AndroidUtilities': '''public class AndroidUtilities {
        public static final java.util.List<Runnable> scheduled = new java.util.ArrayList<>();
        public static void runOnUIThread(Runnable r, long delay) { scheduled.add(r); }
        public static void cancelRunOnUIThread(Runnable r) { scheduled.remove(r); }
    }''',
    'org/telegram/messenger/ChatObject': '''public class ChatObject {
        public static boolean isPublic(org.telegram.tgnet.TLRPC.Chat c) { return c != null && c.isPublicChat; }
    }''',
    'org/telegram/messenger/DialogObject': '''public class DialogObject {
        public static boolean isEncryptedDialog(long did) { return did == 999999L; }
    }''',
    'org/telegram/messenger/MessageObject': '''public class MessageObject {
        public static boolean isVideoDocument(org.telegram.tgnet.TLRPC.Document d) { return d != null; }
    }''',
    'org/telegram/messenger/MessagesController': '''public class MessagesController {
        public static final MessagesController INST = new MessagesController();
        public final java.util.Map<Long, org.telegram.tgnet.TLRPC.Chat> chats = new java.util.HashMap<>();
        public static MessagesController getInstance(int acc) { return INST; }
        public org.telegram.tgnet.TLRPC.Chat getChat(long id) { return chats.get(id); }
    }''',
    'org/telegram/messenger/ImageLocation': '''public class ImageLocation {
        public org.telegram.tgnet.TLRPC.PhotoSize size;
        public static ImageLocation getForPhoto(org.telegram.tgnet.TLRPC.PhotoSize s, org.telegram.tgnet.TLRPC.Photo p) {
            ImageLocation loc = new ImageLocation();
            loc.size = s;
            return loc;
        }
    }''',
    'org/telegram/messenger/FileLoader': '''public class FileLoader {
        public static final int MEDIA_DIR_STORIES = 6;
        public static final int PRIORITY_HIGH = 3;
        public static final FileLoader INST = new FileLoader();
        public static java.io.File storiesDir;
        public static java.io.File normalDir;
        public static java.io.File cacheDir;
        public final java.util.List<String> loadRequests = new java.util.ArrayList<>();
        public static FileLoader getInstance(int acc) { return INST; }
        public static java.io.File getDirectory(int type) { return storiesDir; }
        public static String getAttachFileName(org.telegram.tgnet.TLObject o) {
            if (o instanceof org.telegram.tgnet.TLRPC.Document) return ((org.telegram.tgnet.TLRPC.Document) o).fileName;
            if (o instanceof org.telegram.tgnet.TLRPC.PhotoSize) return ((org.telegram.tgnet.TLRPC.PhotoSize) o).fileName;
            return "";
        }
        public static org.telegram.tgnet.TLRPC.PhotoSize getClosestPhotoSizeWithSize(java.util.ArrayList<org.telegram.tgnet.TLRPC.PhotoSize> sizes, int max) {
            return sizes == null || sizes.isEmpty() ? null : sizes.get(sizes.size() - 1);
        }
        public java.io.File getPathToAttach(org.telegram.tgnet.TLObject o, boolean forceCache) {
            return new java.io.File(forceCache ? cacheDir : normalDir, getAttachFileName(o));
        }
        public void loadFile(org.telegram.tgnet.TLRPC.Document doc, Object parent, int prio, int cacheType) {
            loadRequests.add(doc.fileName);
        }
        public void loadFile(ImageLocation loc, Object parent, String ext, int prio, int cacheType) {
            loadRequests.add(loc.size.fileName);
        }
    }''',
    'org/telegram/messenger/NotificationCenter': '''public class NotificationCenter {
        public static final int fileLoaded = 101;
        public static final int fileLoadFailed = 102;
        public interface NotificationCenterDelegate {
            void didReceivedNotification(int id, int account, Object... args);
        }
        public static final NotificationCenter INST = new NotificationCenter();
        public final java.util.List<NotificationCenterDelegate> loadedObs = new java.util.ArrayList<>();
        public final java.util.List<NotificationCenterDelegate> failedObs = new java.util.ArrayList<>();
        public static NotificationCenter getInstance(int acc) { return INST; }
        public void addObserver(NotificationCenterDelegate d, int id) {
            if (id == fileLoaded) loadedObs.add(d);
            if (id == fileLoadFailed) failedObs.add(d);
        }
        public void removeObserver(NotificationCenterDelegate d, int id) {
            if (id == fileLoaded) loadedObs.remove(d);
            if (id == fileLoadFailed) failedObs.remove(d);
        }
        public void fire(int id, Object... args) {
            java.util.List<NotificationCenterDelegate> list = new java.util.ArrayList<>(id == fileLoaded ? loadedObs : failedObs);
            for (NotificationCenterDelegate d : list) d.didReceivedNotification(id, 0, args);
        }
    }''',
    'org/telegram/messenger/AccountInstance': '''public class AccountInstance {
        public static AccountInstance getInstance(int acc) { return new AccountInstance(); }
    }''',
    'org/telegram/messenger/MessageSuggestionParams': 'public class MessageSuggestionParams {}',
    'org/telegram/messenger/SendMessagesHelper': '''public class SendMessagesHelper {
        public static class SendingMediaInfo {
            public String path;
            public boolean isVideo;
            public String caption;
            public java.util.ArrayList<org.telegram.tgnet.TLRPC.MessageEntity> entities;
        }
        public static final java.util.List<SendingMediaInfo> sent = new java.util.ArrayList<>();
        public static long lastTargetDialogId;
        public static void prepareSendingMedia(AccountInstance ai, java.util.ArrayList<SendingMediaInfo> media, long did,
                MessageObject r1, MessageObject r2, org.telegram.tgnet.tl.TL_stories.StoryItem s, Object q,
                boolean forceDoc, boolean group, MessageObject edit, boolean notify, int sched, int rep, int mode,
                boolean upd, Object ic, Object args, long eff, boolean inv, long stars, long mono, MessageSuggestionParams sp) {
            lastTargetDialogId = did;
            sent.addAll(media);
        }
    }''',
    'org/telegram/ui/Components/BulletinFactory': '''public class BulletinFactory {
        public static BulletinFactory global() { return null; }
        public Bulletin createSimpleBulletin(int icon, CharSequence text) { return new Bulletin(); }
        public static class Bulletin { public void show() {} }
    }''',
    'org/telegram/ui/Stories/StoriesController': '''public class StoriesController {
        public static org.telegram.tgnet.TLRPC.Document selectedOverride;
        public static org.telegram.tgnet.TLRPC.Document getStoryVideoDocument(int acc, org.telegram.tgnet.tl.TL_stories.StoryItem item) {
            return selectedOverride != null ? selectedOverride : (item.media != null ? item.media.getDocument() : null);
        }
    }''',
    'org/telegram/ui/Stories/StoriesUtilities': '''public class StoriesUtilities {
        public static boolean isExpired(int acc, org.telegram.tgnet.tl.TL_stories.StoryItem item) {
            return item != null && item.expired;
        }
    }''',
}

driver = r'''
import org.telegram.messenger.*;
import org.telegram.tgnet.TLRPC;
import org.telegram.tgnet.tl.TL_stories;
import org.telegram.ui.Stories.StoriesController;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.file.Files;

public class StoryHelperTestDriver {
    private static void check(boolean cond, String msg) {
        if (!cond) throw new AssertionError(msg);
    }

    private static File writeBytes(File f, byte[] data) throws Exception {
        f.getParentFile().mkdirs();
        try (FileOutputStream os = new FileOutputStream(f)) { os.write(data); }
        return f;
    }

    public static void main(String[] args) throws Exception {
        File tmp = Files.createTempDirectory("moagram-story-test").toFile();
        FileLoader.storiesDir = new File(tmp, "stories");
        FileLoader.normalDir = new File(tmp, "normal");
        FileLoader.cacheDir = new File(tmp, "cache");
        FileLoader.storiesDir.mkdirs();
        FileLoader.normalDir.mkdirs();
        FileLoader.cacheDir.mkdirs();

        // 1. Decision matrix for shouldForwardStoryAsMedia.
        TL_stories.StoryItem pub = new TL_stories.StoryItem();
        pub.id = 1;
        pub.dialogId = 123L;
        pub.isPublic = true;
        pub.media = new TLRPC.MessageMedia();
        check(!MoagramStoryHelper.shouldForwardStoryAsMedia(0, pub, 456L), "public unrestricted story uses native forward");
        check(MoagramStoryHelper.shouldForwardStoryAsMedia(0, pub, 999999L), "secret chat target must re-upload");

        pub.noforwards = true;
        check(MoagramStoryHelper.shouldForwardStoryAsMedia(0, pub, 456L), "noforwards story must re-upload");
        pub.noforwards = false;

        pub.isPublic = false;
        check(MoagramStoryHelper.shouldForwardStoryAsMedia(0, pub, 456L), "non-public story must re-upload");
        pub.isPublic = true;

        pub.expired = true;
        check(MoagramStoryHelper.shouldForwardStoryAsMedia(0, pub, 456L), "expired non-pinned story must re-upload");
        pub.pinned = true;
        check(!MoagramStoryHelper.shouldForwardStoryAsMedia(0, pub, 456L), "pinned expired public story uses native forward");
        pub.expired = false;
        pub.pinned = false;

        // Private channel story must re-upload.
        TLRPC.Chat privChat = new TLRPC.Chat();
        privChat.isPublicChat = false;
        MessagesController.INST.chats.put(777L, privChat);
        TL_stories.StoryItem chStory = new TL_stories.StoryItem();
        chStory.id = 2;
        chStory.dialogId = -777L;
        chStory.isPublic = true;
        chStory.media = new TLRPC.MessageMedia();
        check(MoagramStoryHelper.shouldForwardStoryAsMedia(0, chStory, 456L), "private channel story must re-upload");

        // Live stream must never try media re-upload.
        chStory.media = new TLRPC.TL_messageMediaVideoStream();
        check(!MoagramStoryHelper.shouldForwardStoryAsMedia(0, chStory, 456L), "live stream must not re-upload");

        // Mod disabled -> never intercept.
        SharedConfig.allowSaveRestrictedMedia = false;
        pub.noforwards = true;
        check(!MoagramStoryHelper.shouldForwardStoryAsMedia(0, pub, 456L), "disabled mod must not intercept");
        SharedConfig.allowSaveRestrictedMedia = true;

        // 2. File resolution with Telegram 13.2 alt_documents in MEDIA_DIR_STORIES.
        TLRPC.Document mainDoc = new TLRPC.Document();
        mainDoc.id = 1001L;
        mainDoc.size = 5_000_000L;
        mainDoc.fileName = "story_main.mp4";
        TLRPC.Document altDoc = new TLRPC.Document();
        altDoc.id = 1002L;
        altDoc.size = 1_500_000L;
        altDoc.fileName = "story_alt.mp4";

        TL_stories.StoryItem vidStory = new TL_stories.StoryItem();
        vidStory.id = 10;
        vidStory.dialogId = 55L;
        vidStory.noforwards = true;
        vidStory.caption = "Secret story caption";
        vidStory.media = new TLRPC.MessageMedia();
        vidStory.media.document = mainDoc;
        vidStory.media.alt_documents.add(altDoc);
        StoriesController.selectedOverride = altDoc;

        // Only alt_document exists in MEDIA_DIR_STORIES -> must resolve it!
        File altFile = writeBytes(new File(FileLoader.storiesDir, "story_alt.mp4"), new byte[]{1, 2, 3, 4});
        File resolved = MoagramStoryHelper.resolveStoryFile(0, vidStory);
        check(altFile.equals(resolved), "must resolve alt_document from MEDIA_DIR_STORIES, got " + resolved);

        // If main document also exists, prefer higher-quality main document.
        File mainFile = writeBytes(new File(FileLoader.storiesDir, "story_main.mp4"), new byte[]{1, 2, 3, 4, 5});
        resolved = MoagramStoryHelper.resolveStoryFile(0, vidStory);
        check(mainFile.equals(resolved), "must prefer main document when available, got " + resolved);

        // 3. Async download via ensureStoryFile when neither exists yet.
        mainFile.delete();
        altFile.delete();
        FileLoader.INST.loadRequests.clear();
        final File[] readyOut = new File[1];
        final boolean[] failedOut = new boolean[1];
        Runnable cancel = MoagramStoryHelper.ensureStoryFile(0, vidStory, f -> readyOut[0] = f, () -> failedOut[0] = true);
        check(cancel != null, "async download should return cancel handle");
        check(FileLoader.INST.loadRequests.contains("story_alt.mp4"), "should request selected video document");
        check(NotificationCenter.INST.loadedObs.size() == 1, "should register fileLoaded observer");

        // Simulate fileLoaded finishing for story_alt.mp4.
        File downloaded = writeBytes(new File(FileLoader.storiesDir, "story_alt.mp4"), new byte[]{9, 8, 7});
        NotificationCenter.INST.fire(NotificationCenter.fileLoaded, "story_alt.mp4", downloaded);
        check(downloaded.equals(readyOut[0]), "onReady should receive downloaded file");
        check(!failedOut[0], "onFailed should not fire");
        check(NotificationCenter.INST.loadedObs.isEmpty(), "observer must be cleaned up after completion");

        // 4. Forward restricted story as media preserves caption & uses resolved file.
        SendMessagesHelper.sent.clear();
        MoagramStoryHelper.forwardStoryAsMedia(0, vidStory, 888L, null, null, true, 0, 0, 0, 0, null);
        check(SendMessagesHelper.sent.size() == 1, "should send 1 media item");
        check(SendMessagesHelper.lastTargetDialogId == 888L, "target dialog mismatch");
        check(downloaded.getAbsolutePath().equals(SendMessagesHelper.sent.get(0).path), "media path mismatch");
        check(SendMessagesHelper.sent.get(0).isVideo, "should mark video story as video");
        check("Secret story caption".equals(SendMessagesHelper.sent.get(0).caption), "caption must be preserved");

        // 5. Cancel cleans up observers without firing callbacks.
        downloaded.delete();
        final boolean[] afterCancel = new boolean[1];
        Runnable cancel2 = MoagramStoryHelper.ensureStoryFile(0, vidStory, f -> afterCancel[0] = true, () -> afterCancel[0] = true);
        check(cancel2 != null, "second async download should return cancel handle");
        cancel2.run();
        check(NotificationCenter.INST.loadedObs.isEmpty(), "cancel must remove loaded observer");
        check(NotificationCenter.INST.failedObs.isEmpty(), "cancel must remove failed observer");
        NotificationCenter.INST.fire(NotificationCenter.fileLoadFailed, "story_alt.mp4", 1);
        check(!afterCancel[0], "cancelled callback must not fire");

        System.out.println("MoagramStoryHelper runtime tests passed");
    }
}
'''

with tempfile.TemporaryDirectory() as td:
    td_path = Path(td)
    src_files = []
    for rel, body in stubs.items():
        pkg, cls = rel.rsplit('/', 1)
        out = td_path / (rel + '.java')
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(f'package {pkg.replace("/", ".")};\n{body}\n')
        src_files.append(str(out))
    driver_path = td_path / 'StoryHelperTestDriver.java'
    driver_path.write_text(driver)
    src_files.append(str(driver_path))
    src_files.append(str(java_root / 'messenger/MoagramStoryHelper.java'))

    classes_dir = td_path / 'classes'
    classes_dir.mkdir()
    subprocess.run(['javac', '-d', str(classes_dir)] + src_files, check=True)
    subprocess.run(['java', '-cp', str(classes_dir), 'StoryHelperTestDriver'], check=True)

print('test-story-save-forward.py passed')
