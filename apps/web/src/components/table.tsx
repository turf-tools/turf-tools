import * as React from "react";

import { cn } from "~/lib/utils";

function Table({
  className,
  containerClassName,
  ...props
}: React.ComponentProps<"table"> & { containerClassName?: string }) {
  return (
    <div
      data-slot="table-container"
      // First and last cells sit flush with the edge, and the scroll edge would
      // clip their focus rings: pad the sides and bottom by the ring width,
      // with matching negative margin and extra width so the table keeps its
      // size and position. No top padding: sticky headers measure `top-0`
      // from inside it, which would let rows show above the header.
      className={cn(
        "relative -mx-0.5 -mb-0.5 w-[calc(100%+4px)] overflow-x-auto px-0.5 pb-0.5",
        containerClassName,
      )}
    >
      <table
        data-slot="table"
        className={cn(
          "w-full caption-bottom text-sm",
          // Outer columns are flush with the table's edges; inner cells
          // keep their horizontal padding for inter-cell gaps.
          "[&_tr>th:first-child]:pl-0 [&_tr>td:first-child]:pl-0",
          "[&_tr>th:last-child]:pr-0 [&_tr>td:last-child]:pr-0",
          className,
        )}
        {...props}
      />
    </div>
  );
}

function TableHeader({ className, ...props }: React.ComponentProps<"thead">) {
  return <thead data-slot="table-header" className={cn(className)} {...props} />;
}

function TableBody({ className, ...props }: React.ComponentProps<"tbody">) {
  return (
    <tbody
      data-slot="table-body"
      className={cn("[&_tr:last-child]:border-0", className)}
      {...props}
    />
  );
}

function TableFooter({ className, ...props }: React.ComponentProps<"tfoot">) {
  return (
    <tfoot
      data-slot="table-footer"
      className={cn("border-t bg-muted/50 font-normal [&>tr]:last:border-b-0", className)}
      {...props}
    />
  );
}

function TableRow({ className, ...props }: React.ComponentProps<"tr">) {
  return (
    // No default row hover / selected state — rows aren't interactive.
    // Actions live in explicit buttons inside each row.
    <tr data-slot="table-row" className={cn(className)} {...props} />
  );
}

function TableHead({ className, ...props }: React.ComponentProps<"th">) {
  return (
    <th
      data-slot="table-head"
      className={cn(
        "h-10 px-2 text-left align-middle font-normal whitespace-nowrap text-muted-foreground [&:has([role=checkbox])]:pr-0",
        className,
      )}
      {...props}
    />
  );
}

function TableCell({ className, ...props }: React.ComponentProps<"td">) {
  return (
    <td
      data-slot="table-cell"
      // Base lives in styles.css as `.table-td`; its padding is the
      // gap between pills and rows.
      className={cn("table-td", className)}
      {...props}
    />
  );
}

function TableCaption({ className, ...props }: React.ComponentProps<"caption">) {
  return (
    <caption
      data-slot="table-caption"
      className={cn("mt-4 text-sm text-muted-foreground", className)}
      {...props}
    />
  );
}

export { Table, TableHeader, TableBody, TableFooter, TableHead, TableRow, TableCell, TableCaption };
