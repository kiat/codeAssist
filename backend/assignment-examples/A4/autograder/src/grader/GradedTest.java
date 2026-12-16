package grader;

import java.lang.annotation.ElementType;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.lang.annotation.Target;

/**
 * Name and point value of a JUnit test, shown to students in results.json.
 * Tests without this annotation are worth 1 point and use the method name.
 */
@Retention(RetentionPolicy.RUNTIME)
@Target(ElementType.METHOD)
public @interface GradedTest {
    String name() default "";

    double points() default 1.0;
}
