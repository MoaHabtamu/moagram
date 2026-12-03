package org.telegram.messenger;

import android.text.TextUtils;

import org.telegram.tgnet.TLRPC;
import org.telegram.tgnet.tl.TL_stories;
import org.telegram.ui.Components.BulletinFactory;
import org.telegram.ui.Stories.StoriesController;
import org.telegram.ui.Stories.StoriesUtilities;

import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;

/**
 * Moagram helpers for reliably saving and forwarding any story (including restricted,
 * private, expired, and multi-quality alt_documents video stories).
 */
public final class MoagramStoryHelper {

    private static final long DOWNLOAD_TIMEOUT_MS = 60_000L;

    private MoagramStoryHelper() {}

    /**
     * Pure decision helper: whether forwarding a story must re-upload its media
     * instead of sending TL_inputMediaStory (which Telegram's server rejects or hides
     * for restricted, non-public, private-channel, expired, or secret-chat forwards).
     */
    public static boolean shouldForwardStoryAsMedia(boolean allowSaveRestrictedMedia,
                                                    boolean isLive,
                                                    boolean noforwards,
                                                    boolean isPublic,
                                                    boolean isChannel,
                                                    boolean channelRestrictedOrPrivate,
                                                    boolean expiredAndNotPinned,
                                                    boolean targetEncrypted) {
        if (!allowSaveRestrictedMedia || isLive) {
            return false;
        }
        return noforwards
                || !isPublic
                || (isChannel && channelRestrictedOrPrivate)
                || expiredAndNotPinned
                || targetEncrypted;
    }

    public static boolean isRestrictedStory(int currentAccount, TL_stories.StoryItem storyItem) {
        return shouldForwardStoryAsMedia(currentAccount, storyItem, 0L);
    }

    public static boolean shouldForwardStoryAsMedia(int currentAccount, TL_stories.StoryItem storyItem, long targetDialogId) {
        if (!SharedConfig.allowSaveRestrictedMedia || storyItem == null || storyItem.media == null) {
            return false;
        }
        boolean isLive = storyItem.media instanceof TLRPC.TL_messageMediaVideoStream;
        boolean isChannel = storyItem.dialogId < 0;
        boolean channelRestrictedOrPrivate = false;
        if (isChannel) {
            TLRPC.Chat chat = MessagesController.getInstance(currentAccount).getChat(-storyItem.dialogId);
            channelRestrictedOrPrivate = chat == null || chat.noforwards || !ChatObject.isPublic(chat);
        }
        boolean expiredAndNotPinned = !storyItem.pinned && StoriesUtilities.isExpired(currentAccount, storyItem);
        boolean targetEncrypted = targetDialogId != 0 && DialogObject.isEncryptedDialog(targetDialogId);
        return shouldForwardStoryAsMedia(
                true,
                isLive,
                storyItem.noforwards,
                storyItem.isPublic,
                isChannel,
                channelRestrictedOrPrivate,
                expiredAndNotPinned,
                targetEncrypted
        );
    }

    /**
     * Collects candidate video documents for a story in priority order:
     * 1) original main document (highest quality),
     * 2) currently selected playback document (may be from alt_documents in Telegram 13.2+),
     * 3) remaining alt_documents sorted largest-first.
     */
    public static ArrayList<TLRPC.Document> collectVideoCandidates(int currentAccount, TL_stories.StoryItem storyItem) {
        ArrayList<TLRPC.Document> result = new ArrayList<>();
        if (storyItem == null || storyItem.media == null) {
            return result;
        }
        HashSet<Long> seenIds = new HashSet<>();
        TLRPC.Document main = storyItem.media.getDocument();
        if (main != null) {
            result.add(main);
            if (main.id != 0) {
                seenIds.add(main.id);
            }
        }
        TLRPC.Document selected = StoriesController.getStoryVideoDocument(currentAccount, storyItem);
        if (selected != null && (selected.id == 0 || !seenIds.contains(selected.id)) && selected != main) {
            result.add(selected);
            if (selected.id != 0) {
                seenIds.add(selected.id);
            }
        }
        if (storyItem.media.alt_documents != null && !storyItem.media.alt_documents.isEmpty()) {
            ArrayList<TLRPC.Document> alts = new ArrayList<>();
            for (int i = 0; i < storyItem.media.alt_documents.size(); i++) {
                TLRPC.Document alt = storyItem.media.alt_documents.get(i);
                if (alt == null || !MessageObject.isVideoDocument(alt)) {
                    continue;
                }
                if (alt.id != 0 && seenIds.contains(alt.id)) {
                    continue;
                }
                alts.add(alt);
                if (alt.id != 0) {
                    seenIds.add(alt.id);
                }
            }
            Collections.sort(alts, (a, b) -> Long.compare(b.size, a.size));
            result.addAll(alts);
        }
        return result;
    }

    /**
     * Resolves an existing, non-empty local file for the given story across attachPath,
     * main/selected/alt video documents, MEDIA_DIR_STORIES, FilePathDatabase, and cache.
     */
    public static File resolveStoryFile(int currentAccount, TL_stories.StoryItem storyItem) {
        if (storyItem == null) {
            return null;
        }
        if (!TextUtils.isEmpty(storyItem.attachPath)) {
            File local = new File(storyItem.attachPath);
            if (isValidFile(local)) {
                return local;
            }
        }
        if (storyItem.media == null) {
            return null;
        }
        FileLoader fileLoader = FileLoader.getInstance(currentAccount);
        File storiesDir = FileLoader.getDirectory(FileLoader.MEDIA_DIR_STORIES);

        if (storyItem.media.getDocument() != null) {
            ArrayList<TLRPC.Document> candidates = collectVideoCandidates(currentAccount, storyItem);
            for (int i = 0; i < candidates.size(); i++) {
                File found = resolveDocumentFile(fileLoader, storiesDir, candidates.get(i));
                if (found != null) {
                    return found;
                }
            }
        } else if (storyItem.media.photo != null && storyItem.media.photo.sizes != null) {
            TLRPC.PhotoSize size = FileLoader.getClosestPhotoSizeWithSize(storyItem.media.photo.sizes, Integer.MAX_VALUE);
            File found = resolvePhotoSizeFile(fileLoader, storiesDir, size);
            if (found != null) {
                return found;
            }
        }
        return null;
    }

    private static File resolveDocumentFile(FileLoader fileLoader, File storiesDir, TLRPC.Document document) {
        if (document == null) {
            return null;
        }
        String fileName = FileLoader.getAttachFileName(document);
        if (storiesDir != null && !TextUtils.isEmpty(fileName)) {
            File inStories = new File(storiesDir, fileName);
            if (isValidFile(inStories)) {
                return inStories;
            }
        }
        File normal = fileLoader.getPathToAttach(document, false);
        if (isValidFile(normal)) {
            return normal;
        }
        File cached = fileLoader.getPathToAttach(document, true);
        if (isValidFile(cached)) {
            return cached;
        }
        return null;
    }

    private static File resolvePhotoSizeFile(FileLoader fileLoader, File storiesDir, TLRPC.PhotoSize size) {
        if (size == null) {
            return null;
        }
        File cached = fileLoader.getPathToAttach(size, true);
        if (isValidFile(cached)) {
            return cached;
        }
        File normal = fileLoader.getPathToAttach(size, false);
        if (isValidFile(normal)) {
            return normal;
        }
        String fileName = FileLoader.getAttachFileName(size);
        if (storiesDir != null && !TextUtils.isEmpty(fileName)) {
            File inStories = new File(storiesDir, fileName);
            if (isValidFile(inStories)) {
                return inStories;
            }
        }
        return null;
    }

    private static boolean isValidFile(File file) {
        return file != null && file.exists() && file.length() > 0;
    }

    /**
     * Ensures the story's media file is available on disk, kicking off a high-priority
     * download if needed and invoking {@code onReady} once available.
     *
     * @return a cancel runnable if an async download was started, or {@code null} if resolved synchronously.
     */
    public static Runnable ensureStoryFile(int currentAccount,
                                           TL_stories.StoryItem storyItem,
                                           Utilities.Callback<File> onReady,
                                           Runnable onFailed) {
        File existing = resolveStoryFile(currentAccount, storyItem);
        if (existing != null) {
            if (onReady != null) {
                onReady.run(existing);
            }
            return null;
        }
        if (storyItem == null || storyItem.media == null || storyItem.media instanceof TLRPC.TL_messageMediaVideoStream) {
            if (onFailed != null) {
                onFailed.run();
            }
            return null;
        }

        final HashSet<String> watchedNames = new HashSet<>();
        TLRPC.Document targetDoc = null;
        TLRPC.Photo targetPhoto = null;
        TLRPC.PhotoSize targetPhotoSize = null;

        if (storyItem.media.getDocument() != null) {
            ArrayList<TLRPC.Document> candidates = collectVideoCandidates(currentAccount, storyItem);
            for (int i = 0; i < candidates.size(); i++) {
                String name = FileLoader.getAttachFileName(candidates.get(i));
                if (!TextUtils.isEmpty(name)) {
                    watchedNames.add(name);
                }
            }
            targetDoc = StoriesController.getStoryVideoDocument(currentAccount, storyItem);
            if (targetDoc == null) {
                targetDoc = storyItem.media.getDocument();
            }
        } else if (storyItem.media.photo != null && storyItem.media.photo.sizes != null) {
            targetPhoto = storyItem.media.photo;
            targetPhotoSize = FileLoader.getClosestPhotoSizeWithSize(targetPhoto.sizes, Integer.MAX_VALUE);
            if (targetPhotoSize != null) {
                String name = FileLoader.getAttachFileName(targetPhotoSize);
                if (!TextUtils.isEmpty(name)) {
                    watchedNames.add(name);
                }
            }
        }

        if (watchedNames.isEmpty() || (targetDoc == null && targetPhotoSize == null)) {
            if (onFailed != null) {
                onFailed.run();
            }
            return null;
        }

        final String primaryName = targetDoc != null
                ? FileLoader.getAttachFileName(targetDoc)
                : FileLoader.getAttachFileName(targetPhotoSize);

        final boolean[] finished = new boolean[]{false};
        final NotificationCenter notificationCenter = NotificationCenter.getInstance(currentAccount);
        final Runnable[] timeoutRef = new Runnable[1];
        final NotificationCenter.NotificationCenterDelegate[] observerRef = new NotificationCenter.NotificationCenterDelegate[1];

        final Runnable cleanup = () -> {
            if (observerRef[0] != null) {
                notificationCenter.removeObserver(observerRef[0], NotificationCenter.fileLoaded);
                notificationCenter.removeObserver(observerRef[0], NotificationCenter.fileLoadFailed);
                observerRef[0] = null;
            }
            if (timeoutRef[0] != null) {
                AndroidUtilities.cancelRunOnUIThread(timeoutRef[0]);
                timeoutRef[0] = null;
            }
        };

        observerRef[0] = (id, account, args) -> {
            if (finished[0] || args == null || args.length == 0 || !(args[0] instanceof String)) {
                return;
            }
            String location = (String) args[0];
            if (!watchedNames.contains(location)) {
                return;
            }
            if (id == NotificationCenter.fileLoaded) {
                File loaded = args.length > 1 && args[1] instanceof File ? (File) args[1] : null;
                if (!isValidFile(loaded)) {
                    loaded = resolveStoryFile(currentAccount, storyItem);
                }
                if (isValidFile(loaded)) {
                    finished[0] = true;
                    cleanup.run();
                    if (onReady != null) {
                        onReady.run(loaded);
                    }
                }
            } else if (id == NotificationCenter.fileLoadFailed) {
                File fallback = resolveStoryFile(currentAccount, storyItem);
                if (isValidFile(fallback)) {
                    finished[0] = true;
                    cleanup.run();
                    if (onReady != null) {
                        onReady.run(fallback);
                    }
                } else if (TextUtils.equals(location, primaryName)) {
                    finished[0] = true;
                    cleanup.run();
                    if (onFailed != null) {
                        onFailed.run();
                    }
                }
            }
        };

        timeoutRef[0] = () -> {
            if (finished[0]) {
                return;
            }
            finished[0] = true;
            cleanup.run();
            File fallback = resolveStoryFile(currentAccount, storyItem);
            if (isValidFile(fallback)) {
                if (onReady != null) {
                    onReady.run(fallback);
                }
            } else if (onFailed != null) {
                onFailed.run();
            }
        };

        notificationCenter.addObserver(observerRef[0], NotificationCenter.fileLoaded);
        notificationCenter.addObserver(observerRef[0], NotificationCenter.fileLoadFailed);
        AndroidUtilities.runOnUIThread(timeoutRef[0], DOWNLOAD_TIMEOUT_MS);

        if (targetDoc != null) {
            FileLoader.getInstance(currentAccount).loadFile(targetDoc, storyItem, FileLoader.PRIORITY_HIGH, 0);
        } else {
            FileLoader.getInstance(currentAccount).loadFile(ImageLocation.getForPhoto(targetPhotoSize, targetPhoto), storyItem, "jpg", FileLoader.PRIORITY_HIGH, 0);
        }

        // Re-check immediately in case the file finished between initial check and observer registration.
        File nowReady = resolveStoryFile(currentAccount, storyItem);
        if (isValidFile(nowReady) && !finished[0]) {
            finished[0] = true;
            cleanup.run();
            if (onReady != null) {
                onReady.run(nowReady);
            }
            return null;
        }

        return () -> {
            if (!finished[0]) {
                finished[0] = true;
                cleanup.run();
            }
        };
    }

    /**
     * Forwards a restricted/private/expired story by ensuring its media file is cached locally
     * and uploading it as fresh photo/video media (preserving caption and entities) to the target chat.
     */
    public static void forwardStoryAsMedia(int currentAccount,
                                           TL_stories.StoryItem storyItem,
                                           long targetDialogId,
                                           MessageObject replyToMsg,
                                           MessageObject replyToTopMsg,
                                           boolean notify,
                                           int scheduleDate,
                                           int scheduleRepeatPeriod,
                                           long payStars,
                                           long monoForumPeerId,
                                           MessageSuggestionParams suggestionParams) {
        if (storyItem == null || targetDialogId == 0) {
            return;
        }
        final boolean isVideo = storyItem.media != null && MessageObject.isVideoDocument(storyItem.media.getDocument());
        ensureStoryFile(currentAccount, storyItem, file -> {
            if (!isValidFile(file)) {
                return;
            }
            SendMessagesHelper.SendingMediaInfo info = new SendMessagesHelper.SendingMediaInfo();
            info.path = file.getAbsolutePath();
            info.isVideo = isVideo;
            if (!TextUtils.isEmpty(storyItem.caption)) {
                info.caption = storyItem.caption;
                if (storyItem.entities != null && !storyItem.entities.isEmpty()) {
                    info.entities = new ArrayList<>(storyItem.entities);
                }
            }
            ArrayList<SendMessagesHelper.SendingMediaInfo> media = new ArrayList<>(1);
            media.add(info);
            SendMessagesHelper.prepareSendingMedia(
                    AccountInstance.getInstance(currentAccount),
                    media,
                    targetDialogId,
                    replyToMsg,
                    replyToTopMsg,
                    null,
                    null,
                    false,
                    false,
                    null,
                    notify,
                    scheduleDate,
                    scheduleRepeatPeriod,
                    0,
                    false,
                    null,
                    null,
                    0,
                    false,
                    payStars,
                    monoForumPeerId,
                    suggestionParams
            );
        }, () -> {
            FileLog.e("MoagramStoryHelper: failed to download story media for forward, storyId=" + storyItem.id);
            BulletinFactory global = BulletinFactory.global();
            if (global != null) {
                global.createSimpleBulletin(R.raw.error, LocaleController.getString(R.string.PleaseDownload)).show();
            }
        });
    }
}
