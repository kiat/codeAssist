package grader;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.junit.runner.Description;
import org.junit.runner.JUnitCore;
import org.junit.runner.Request;
import org.junit.runner.notification.Failure;
import org.junit.runner.notification.RunListener;
import org.junit.runners.model.TestTimedOutException;

/**
 * Runs JUnit 4 test classes and writes a Gradescope-format results.json.
 *
 * Usage: java grader.Runner <results.json path> <TestClass> [<TestClass> ...]
 *
 * Every test is listed up front with 0 points, so a test that never runs
 * (for example because the student's class failed to load) still shows up
 * and the maximum score stays the same.
 */
public class Runner {
    private static final int MAX_OUTPUT_CHARS = 2000;

    private static class Result {
        final String name;
        final double maxScore;
        double score = 0;
        String status = "failed";
        String output = "This test did not run.";

        Result(String name, double maxScore) {
            this.name = name;
            this.maxScore = maxScore;
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("Usage: java grader.Runner <results.json> <TestClass>...");
            System.exit(2);
        }
        Map<String, Result> results = new LinkedHashMap<>();
        List<Class<?>> testClasses = new ArrayList<>();
        for (int i = 1; i < args.length; i++) {
            Class<?> testClass = Class.forName(args[i]);
            testClasses.add(testClass);
            for (Description test : Request.aClass(testClass).getRunner().getDescription().getChildren()) {
                results.put(test.getDisplayName(), newResult(test));
            }
        }

        long start = System.currentTimeMillis();
        JUnitCore junit = new JUnitCore();
        junit.addListener(new RunListener() {
            @Override
            public void testStarted(Description test) {
                Result result = results.computeIfAbsent(test.getDisplayName(), k -> newResult(test));
                result.score = result.maxScore;
                result.status = "passed";
                result.output = "";
            }

            @Override
            public void testFailure(Failure failure) {
                Result result = results.get(failure.getDescription().getDisplayName());
                if (result == null) {
                    // A class-level failure (e.g. a static initializer threw): every
                    // test in that class keeps its "did not run" entry.
                    for (Result r : results.values()) {
                        if (r.output.equals("This test did not run.")) {
                            r.output = "This test did not run: " + describe(failure.getException());
                        }
                    }
                    return;
                }
                result.score = 0;
                result.status = "failed";
                result.output = describe(failure.getException());
            }
        });
        junit.run(testClasses.toArray(new Class<?>[0]));
        double seconds = (System.currentTimeMillis() - start) / 1000.0;

        Files.write(Paths.get(args[0]), toJson(results, seconds).getBytes(StandardCharsets.UTF_8));
        // Student code may leave threads running (e.g. a test that timed out).
        System.exit(0);
    }

    private static Result newResult(Description test) {
        GradedTest graded = test.getAnnotation(GradedTest.class);
        String name = graded != null && !graded.name().isEmpty() ? graded.name() : test.getMethodName();
        return new Result(name, graded != null ? graded.points() : 1.0);
    }

    private static String describe(Throwable error) {
        String message = error.getMessage();
        String text;
        if (error instanceof TestTimedOutException) {
            text = "Timed out: your code took longer than " + ((TestTimedOutException) error).getTimeout()
                    + " ms. Check for an infinite loop.";
        } else if (error instanceof AssertionError) {
            text = message != null ? message : "Assertion failed";
        } else {
            text = "Your code threw " + error.getClass().getName() + (message != null ? ": " + message : "");
        }
        return text.length() > MAX_OUTPUT_CHARS ? text.substring(0, MAX_OUTPUT_CHARS) + "..." : text;
    }

    private static String toJson(Map<String, Result> results, double seconds) {
        double total = 0;
        StringBuilder tests = new StringBuilder();
        for (Result r : results.values()) {
            total += r.score;
            if (tests.length() > 0) {
                tests.append(",\n");
            }
            tests.append("    {\"name\": ").append(quote(r.name))
                    .append(", \"score\": ").append(r.score)
                    .append(", \"max_score\": ").append(r.maxScore)
                    .append(", \"status\": ").append(quote(r.status))
                    .append(", \"output\": ").append(quote(r.output))
                    .append("}");
        }
        return "{\n  \"score\": " + total + ",\n  \"execution_time\": " + seconds
                + ",\n  \"visibility\": \"visible\",\n  \"tests\": [\n" + tests + "\n  ]\n}\n";
    }

    private static String quote(String s) {
        StringBuilder out = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"': out.append("\\\""); break;
                case '\\': out.append("\\\\"); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                default:
                    if (c < 0x20) {
                        out.append(String.format("\\u%04x", (int) c));
                    } else {
                        out.append(c);
                    }
            }
        }
        return out.append('"').toString();
    }
}
