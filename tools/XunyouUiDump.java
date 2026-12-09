import java.io.File;
import java.lang.reflect.Method;

public final class XunyouUiDump implements Runnable {
    public void run() {
        try {
            Thread.sleep(20000);
            System.err.println("ERROR: UI snapshot timed out.");
            System.exit(1);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }

    public static void main(String[] args) {
        Thread deadline = new Thread(new XunyouUiDump());
        deadline.setDaemon(true);
        deadline.start();
        int result = 0;
        Object wrapper = null;
        Class<?> wrapperClass = null;
        try {
            if (args.length != 1) {
                throw new IllegalArgumentException("Expected one output XML path.");
            }
            wrapperClass = Class.forName("com.android.uiautomator.core.UiAutomationShellWrapper");
            wrapper = wrapperClass.getConstructor().newInstance();
            wrapperClass.getMethod("connect").invoke(wrapper);
            wrapperClass.getMethod("setCompressedLayoutHierarchy", boolean.class).invoke(wrapper, true);
            Object automation = wrapperClass.getMethod("getUiAutomation").invoke(wrapper);
            Method getRoot = Class.forName("android.app.UiAutomation").getMethod("getRootInActiveWindow");
            Object root = null;
            // Allow the accessibility bridge to connect without waiting for animations to stop.
            for (int attempt = 0; attempt < 10 && root == null; attempt++) {
                Thread.sleep(200);
                root = getRoot.invoke(automation);
            }
            if (root == null) {
                throw new IllegalStateException("No active accessibility root.");
            }
            Class<?> displayManagerClass = Class.forName("android.hardware.display.DisplayManagerGlobal");
            Object displayManager = displayManagerClass.getMethod("getInstance").invoke(null);
            Object display = displayManagerClass.getMethod("getRealDisplay", int.class).invoke(displayManager, 0);
            Class<?> displayClass = Class.forName("android.view.Display");
            Class<?> pointClass = Class.forName("android.graphics.Point");
            Object size = pointClass.getConstructor().newInstance();
            displayClass.getMethod("getSize", pointClass).invoke(display, size);
            File output = new File(args[0]);
            Class.forName("com.android.uiautomator.core.AccessibilityNodeInfoDumper")
                .getMethod("dumpWindowToFile", Class.forName("android.view.accessibility.AccessibilityNodeInfo"),
                    File.class, int.class, int.class, int.class)
                .invoke(null, root, output, displayClass.getMethod("getRotation").invoke(display),
                    pointClass.getField("x").getInt(size), pointClass.getField("y").getInt(size));
            if (!output.isFile() || output.length() == 0) {
                throw new IllegalStateException("UI snapshot was not written.");
            }
            System.out.println("DUEL_UI_SNAPSHOT_OK");
        } catch (Exception error) {
            error.printStackTrace(System.err);
            result = 1;
        } finally {
            if (wrapper != null && wrapperClass != null) {
                try {
                    wrapperClass.getMethod("disconnect").invoke(wrapper);
                } catch (Exception error) {
                    error.printStackTrace(System.err);
                    result = 1;
                }
            }
        }
        System.exit(result);
    }
}
