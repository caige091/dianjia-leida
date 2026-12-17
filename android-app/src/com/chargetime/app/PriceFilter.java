package com.chargetime.app;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;

/** Time windows are half-open and repeat the latest daily price table. */
public final class PriceFilter {
    private PriceFilter() {}

    public enum Mode { MINIMUM, MAXIMUM, ALL }

    public static final class Period {
        public final int start, end;
        public final Double price;
        public Period(int start, int end, Double price) {
            this.start = start; this.end = end; this.price = price;
        }
    }

    public static final class Result {
        public final boolean complete, hasPrice;
        public final double minPrice, maxPrice;
        private Result(boolean complete, boolean hasPrice, double minPrice, double maxPrice) {
            this.complete = complete; this.hasPrice = hasPrice;
            this.minPrice = minPrice; this.maxPrice = maxPrice;
        }
        public boolean matches(Double lower, Double upper, Mode mode) {
            if (!complete || !hasPrice || mode == null) return false;
            if (lower != null && (Double.isNaN(lower) || Double.isInfinite(lower))) return false;
            if (upper != null && (Double.isNaN(upper) || Double.isInfinite(upper))) return false;
            if (lower != null && upper != null && lower > upper) return false;
            double low = mode == Mode.MAXIMUM ? maxPrice : minPrice;
            double high = mode == Mode.MINIMUM ? minPrice : maxPrice;
            return (lower == null || low >= lower) && (upper == null || high <= upper);
        }
    }

    /** Start and end are minutes after midnight; equal means 24 hours. */
    public static Result evaluate(List<Period> periods, int start, int end) {
        if (start < 0 || start >= 1440 || end < 0 || end >= 1440)
            throw new IllegalArgumentException("Invalid time window");
        int windowEnd = end <= start ? end + 1440 : end;
        List<int[]> covered = new ArrayList<>();
        double min = Double.POSITIVE_INFINITY, max = Double.NEGATIVE_INFINITY;
        if (periods != null) for (Period p : periods) {
            if (p == null || p.start < 0 || p.start >= 1440 || p.end <= p.start || p.end > 1440
                    || p.price == null || Double.isNaN(p.price) || Double.isInfinite(p.price) || p.price < 0)
                continue;
            for (int day = 0; day <= 1; day++) {
                int from = Math.max(start, p.start + day * 1440);
                int to = Math.min(windowEnd, p.end + day * 1440);
                if (from < to) {
                    covered.add(new int[]{from, to});
                    min = Math.min(min, p.price);
                    max = Math.max(max, p.price);
                }
            }
        }
        Collections.sort(covered, new Comparator<int[]>() {
            public int compare(int[] a, int[] b) { return Integer.compare(a[0], b[0]); }
        });
        int cursor = start;
        for (int[] part : covered) {
            if (part[0] > cursor) break;
            cursor = Math.max(cursor, part[1]);
        }
        boolean hasPrice = !covered.isEmpty();
        return new Result(hasPrice && cursor >= windowEnd, hasPrice,
                hasPrice ? min : Double.NaN, hasPrice ? max : Double.NaN);
    }
}
