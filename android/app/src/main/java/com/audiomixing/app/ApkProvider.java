package com.audiomixing.app;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;

/**
 * ★ 2026-12-19：给系统安装器提供只读的 APK Content URI。
 *
 * <p>Android 7+ 禁止把 {@code file://} 路径直接交给别的应用（FileUriExposedException），
 * 系统安装器必须通过 ContentProvider 的 {@code content://} URI 读取安装包。本工程零依赖
 * （不引 AndroidX FileProvider），所以自己写一个最小只读实现：
 * <ul>
 *   <li>只暴露应用私有目录 {@code filesDir/updates/} 下的 {@code .apk} 文件；</li>
 *   <li>拒绝路径穿越（{@code ..} / 斜杠）与写模式；</li>
 *   <li>不导出（exported=false），只靠 Intent 的 {@code FLAG_GRANT_READ_URI_PERMISSION}
 *       临时授权给系统安装器。</li>
 * </ul>
 */
public final class ApkProvider extends ContentProvider {

    public static final String AUTHORITY = "com.audiomixing.app.apk";
    private static final String[] DEFAULT_COLUMNS = {
            OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};

    /** 构造安装器要读取的 content:// URI（文件名必须已通过安全校验）。 */
    public static Uri uriFor(String filename) {
        return Uri.parse("content://" + AUTHORITY + "/" + Uri.encode(filename));
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    private File resolve(Uri uri) throws FileNotFoundException {
        Context ctx = getContext();
        if (ctx == null || uri == null) {
            throw new FileNotFoundException("没有上下文");
        }
        String name = uri.getLastPathSegment();
        if (name == null || name.isEmpty() || !Updater.isSafeApkName(name)
                || !name.toLowerCase(java.util.Locale.ROOT).endsWith(".apk")) {
            throw new FileNotFoundException("文件名不合法");
        }
        File dir = new File(ctx.getFilesDir(), Updater.UPDATES_DIR);
        File file = new File(dir, name);
        try {
            String base = dir.getCanonicalPath() + File.separator;
            if (!file.getCanonicalPath().startsWith(base)) {
                throw new FileNotFoundException("路径越界");
            }
        } catch (IOException e) {
            throw new FileNotFoundException("路径解析失败");
        }
        if (!file.isFile()) {
            throw new FileNotFoundException("安装包不存在");
        }
        return file;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (mode != null && (mode.contains("w") || mode.contains("+") || mode.contains("t"))) {
            throw new SecurityException("只读提供安装包");
        }
        File file = resolve(uri);
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public String getType(Uri uri) {
        return Updater.APK_MIME;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection,
                        String[] selectionArgs, String sortOrder) {
        File file;
        try {
            file = resolve(uri);
        } catch (FileNotFoundException e) {
            return null;
        }
        String[] cols = (projection != null && projection.length > 0)
                ? projection : DEFAULT_COLUMNS;
        MatrixCursor cursor = new MatrixCursor(cols, 1);
        Object[] row = new Object[cols.length];
        for (int i = 0; i < cols.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) {
                row[i] = file.getName();
            } else if (OpenableColumns.SIZE.equals(cols[i])) {
                row[i] = file.length();
            } else {
                row[i] = null;
            }
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("只读提供安装包");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("只读提供安装包");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("只读提供安装包");
    }
}
